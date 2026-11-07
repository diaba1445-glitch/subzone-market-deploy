from __future__ import annotations

import asyncio
import html
import logging
import math
import threading
import time
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select, update

from .config import Settings
from .db import SessionLocal
from .models import (
    AuditLog,
    Category,
    CheckoutSession,
    CustomerTicketBalance,
    Giveaway,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Product,
    PromoCode,
    Provider,
    User,
    UserWallet,
)
from .pricing import money
from .providers.insightx import InsightXProvider
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .providers.reseller import ResellerAPIProvider
from .providers.registry import get_supplier_provider
from .services.capacity import SupplierCapacityService
from .services.effective_capacity import EffectiveCapacityService
from .services.catalog import CatalogService, CatalogSyncLockedError, reorder_by_availability, resolve_final_price
from .providers.base import ProviderError
from .services.export_service import ExcelExportService, ExportFilterError
from .services.fulfillment import FulfillmentService, sanitize_delivery_code
from .services.input_collector import InputCollectorService, InputSchemaError
from .services.notifications import NotificationService
from .services.orders import CheckoutError, OrderService
from .services.promocode_service import PromoCodeService
from .services.support_purchase import (
    create_support_purchase_inquiry,
    purchase_inquiry_reference,
    support_provider_availability_by_product,
    support_purchase_is_available,
    support_purchase_url,
)
from .redis_client import GiveawayPromoCooldownManager, TelegramStateManager, get_redis_client

from .services.giveaway_service import AttemptResultType, GiveawayService, utc_now
from .services.pricing_settings_service import PricingSettingsService
from .services.payment_methods_settings_service import PaymentMethodsSettingsService
from .services.promotions_service import DEFAULT_PROMOTIONS_TEXT, PromotionsService
from .state_machine import OrderStatus
from .telegram_icons import get_product_custom_emoji_id
from .i18n import (
    resolve_lang,
    t_btn,
    t_deposit_amount_prompt,
    t_deposit_cancelled,
    t_deposit_confirmed,
    t_deposit_failed_notice,
    t_deposit_init,
    t_deposit_invalid_amount,
    t_deposit_invalid_phone,
    t_deposit_method_prompt,
    t_deposit_phone_prompt,
    t_luck_arena_screen,
    t_market_miniapp_text,
    t_product_deep_link,
    t_referral_welcome_active_gw,
    t_referral_welcome_global_gw,
    t_referral_welcome_lucky_box,
    t_referral_welcome_wallet,
    t_referrer_notification_gw,
    t_referrer_notification_lucky_box,
    t_referrer_notification_wallet,
    t_store_header,
    t_tickets_screen,
    t_wallet_dashboard,
)

logger = logging.getLogger(__name__)

ADMIN_PAGE_SIZE = 8
CATALOG_PAGE_SIZE = 5
# Minimum seconds a user must wait between giveaway-chance promo code redemptions.
# Prevents rapid back-to-back code stacking to accumulate bonus tickets.
# Applies only to GIVEAWAY_CHANCE reward type; discount/product/message codes are unaffected.
PROMO_GIVEAWAY_COOLDOWN_SECONDS = 60
# Seconds before an admin conversational state entry (e.g. "awaiting_price_input") expires.
# After this window, stale entries are discarded and the message is NOT interpreted as input.
ADMIN_STATE_TTL_SECONDS = 300



def validate_admin_price_input(raw_text: str) -> Decimal:
    """Validate user input for price change.

    Accepts standard numeric decimal strings (e.g. '800', '800.00', '799.50', '0').
    Rejects negative numbers, excessive decimal places (>2), letters, commas, or empty input.
    """
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("Price cannot be empty.")
    if "," in text or " " in text or any(ch.isalpha() for ch in text):
        raise ValueError("Invalid price format. Send numbers only (e.g. 800 or 799.50).")
    try:
        val = Decimal(text)
    except Exception as exc:
        raise ValueError("Invalid price format. Use numbers and optional decimal point.") from exc
    if val < Decimal("0"):
        raise ValueError("Price cannot be negative.")
    if val.as_tuple().exponent < -2:
        raise ValueError("Price cannot have more than 2 decimal places.")
    return money(val)


PUBLIC_BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "Open SubZone Store"},
    {"command": "store", "description": "Browse products"},
    {"command": "orders", "description": "My orders"},
    {"command": "payments", "description": "Payment methods"},
    {"command": "offers", "description": "Promotions"},
    {"command": "account", "description": "My account"},
    {"command": "support", "description": "Contact support"},
    {"command": "help", "description": "Help"},
]

ADMIN_BOT_COMMANDS: list[dict[str, str]] = PUBLIC_BOT_COMMANDS + [
    {"command": "admin", "description": "Open admin control panel"},
    {"command": "pricing", "description": "View pricing settings"},
    {"command": "changeprice", "description": "Change product price"},
    {"command": "hideproduct", "description": "Hide product from customer store"},
    {"command": "showproduct", "description": "Show product in customer store"},
    {"command": "reorderproducts", "description": "Reorder product display order"},
    {"command": "setmarkup", "description": "Set default markup percentage"},
    {"command": "setminprofit", "description": "Set minimum profit"},
    {"command": "setgatewayfee", "description": "Set estimated gateway fee"},
    {"command": "setriskreserve", "description": "Set risk reserve"},
    {"command": "setprice", "description": "Set product selling price"},
    {"command": "clearprice", "description": "Remove product price override"},
    {"command": "priceinfo", "description": "View product pricing details"},
    {"command": "sync", "description": "Sync product catalog"},
    {"command": "export_sales", "description": "Export sales report to Excel"},
    {"command": "broadcast", "description": "Broadcast message to all users"},
]


class TelegramApiError(RuntimeError):
    pass


def _detect_image_mime(filename: str, content: bytes) -> tuple[str, str]:
    """Detect appropriate filename and MIME type for Telegram photo multipart delivery."""
    lower_fn = filename.lower()
    if lower_fn.endswith(".webp") or (content.startswith(b"RIFF") and b"WEBP" in content[:16]):
        return "photo.webp", "image/webp"
    if lower_fn.endswith(".png") or content.startswith(b"\x89PNG"):
        return "photo.png", "image/png"
    if lower_fn.endswith(".gif") or content.startswith(b"GIF8"):
        return "photo.gif", "image/gif"
    return "photo.jpg", "image/jpeg"


class TelegramClient:
    def __init__(self, settings: Settings) -> None:
        if not settings.telegram_bot_token:
            raise TelegramApiError("Telegram bot token is not configured")
        self.settings = settings
        self.base_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
        # Use a split timeout so that:
        #   - connect / write / pool use a short 10-second limit
        #   - read uses 15 seconds for normal API calls
        # get_updates() overrides the read timeout per-call so the Telegram
        # long-poll window fits comfortably.
        self.client = httpx.Client(
            timeout=httpx.Timeout(connect=10, read=15, write=10, pool=10)
        )

    def _call(self, method: str, data: dict[str, Any]) -> Any:
        try:
            response = self.client.post(f"{self.base_url}/{method}", json=data)
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramApiError(f"Telegram API request failed: {method}") from exc
        if not payload.get("ok"):
            http_status = response.status_code
            tg_error_code = payload.get("error_code", "?")
            description = payload.get("description", "(no description)")
            raise TelegramApiError(
                f"Telegram API rejected {method}: "
                f"http={http_status} code={tg_error_code} desc={description!r}"
            )
        return payload.get("result")

    def get_me(self) -> dict[str, Any]:
        return self._call("getMe", {}) or {}

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> Any:
        data: dict[str, Any] = {"chat_id": telegram_user_id, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            data["reply_markup"] = reply_markup
        return self._call("sendMessage", data)

    def send_photo(
        self,
        telegram_user_id: int,
        photo: str | bytes,
        caption: str | None = None,
        reply_markup: dict | None = None,
    ) -> Any:
        data: dict[str, Any] = {"chat_id": telegram_user_id, "parse_mode": "HTML"}
        if caption:
            data["caption"] = caption
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup) if isinstance(reply_markup, dict) else reply_markup

        photo_bytes: bytes | None = None
        photo_filename: str = "photo.jpg"
        photo_mime: str = "image/jpeg"

        if isinstance(photo, bytes):
            photo_bytes = photo
            photo_filename, photo_mime = _detect_image_mime("photo.jpg", photo_bytes)
        elif isinstance(photo, str):
            clean_photo = photo.strip()
            # 1. Check if photo references an upload asset (disk or DB persistent recovery)
            if "/uploads/" in clean_photo or clean_photo.startswith("uploads/"):
                subpath = clean_photo.split("uploads/")[-1].split("?")[0].lstrip("/\\")
                try:
                    from .services.image_storage import resolve_image_asset
                    upload_dir_cfg = getattr(self.settings, "upload_dir", None)
                    photo_bytes, photo_mime = resolve_image_asset(subpath, upload_dir=upload_dir_cfg)
                    ext = Path(subpath).suffix or ".webp"
                    photo_filename = f"photo{ext}"
                except Exception as err:
                    logger.warning("Failed resolving upload asset %s: %s", subpath, err)

            # 1b. Check if photo references static assets directory
            if photo_bytes is None and ("/assets/" in clean_photo or clean_photo.startswith("assets/")):
                subpath = clean_photo.split("assets/")[-1].split("?")[0].lstrip("/\\")
                asset_path = Path("assets") / subpath
                if asset_path.exists():
                    try:
                        photo_bytes = asset_path.read_bytes()
                        photo_filename, photo_mime = _detect_image_mime(asset_path.name, photo_bytes)
                    except Exception as asset_err:
                        logger.warning("Failed reading asset %s: %s", subpath, asset_err)

            # 2. If not found locally and is HTTP URL, attempt to prefetch directly
            if photo_bytes is None and (clean_photo.startswith("http://") or clean_photo.startswith("https://")):
                try:
                    with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                        resp = client.get(clean_photo)
                        if resp.status_code == 200 and resp.content:
                            photo_bytes = resp.content
                            ct = resp.headers.get("content-type", "").split(";")[0].strip()
                            photo_filename, photo_mime = _detect_image_mime(clean_photo.split("?")[0], photo_bytes)
                            if ct.startswith("image/"):
                                photo_mime = ct
                        elif resp.status_code == 404:
                            raise TelegramApiError(
                                f"Attached image URL returned HTTP 404 Not Found: {clean_photo}. "
                                f"The image file does not exist or has expired. Please upload a new image."
                            )
                except TelegramApiError:
                    raise
                except Exception as fetch_exc:
                    logger.warning("Could not prefetch image URL %s: %s; falling back to URL string", clean_photo, fetch_exc)

        if photo_bytes is not None:
            files = {"photo": (photo_filename, photo_bytes, photo_mime)}
            try:
                response = self.client.post(f"{self.base_url}/sendPhoto", data=data, files=files)
                payload = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise TelegramApiError("Telegram API request failed: sendPhoto") from exc
            if not payload.get("ok"):
                http_status = response.status_code
                tg_error_code = payload.get("error_code", "?")
                description = payload.get("description", "(no description)")
                raise TelegramApiError(
                    f"Telegram API rejected sendPhoto: "
                    f"http={http_status} code={tg_error_code} desc={description!r}"
                )
            return payload.get("result")
        else:
            data["photo"] = photo
            try:
                return self._call("sendPhoto", data)
            except TelegramApiError as call_err:
                err_str = str(call_err)
                if "failed to get HTTP URL content" in err_str:
                    raise TelegramApiError(
                        f"Telegram rejected image URL: {photo} (failed to get HTTP URL content). "
                        f"The file was not found (404) or could not be reached by Telegram. "
                        f"Please upload a new image directly."
                    ) from call_err
                raise

    def send_video(
        self,
        telegram_user_id: int,
        video: str | bytes,
        caption: str | None = None,
        reply_markup: dict | None = None,
    ) -> Any:
        """Send a video via sendVideo.

        ``video`` may be raw MP4 bytes (multipart upload), a public HTTPS URL
        (Telegram fetches it, 20 MB limit) or a Telegram ``file_id`` previously
        returned by Telegram (re-use, no upload cost).
        Uses an extended read/write timeout because uploads can be tens of MB.
        """
        data: dict[str, Any] = {
            "chat_id": telegram_user_id,
            "parse_mode": "HTML",
            "supports_streaming": "true",
        }
        if caption:
            data["caption"] = caption
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup) if isinstance(reply_markup, dict) else reply_markup

        video_timeout = httpx.Timeout(connect=10, read=120, write=300, pool=10)
        files: dict[str, Any] | None = None
        if isinstance(video, bytes):
            files = {"video": ("video.mp4", video, "video/mp4")}
        else:
            data["video"] = video.strip()

        try:
            response = self.client.post(
                f"{self.base_url}/sendVideo", data=data, files=files, timeout=video_timeout
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramApiError("Telegram API request failed: sendVideo") from exc
        if not payload.get("ok"):
            http_status = response.status_code
            tg_error_code = payload.get("error_code", "?")
            description = payload.get("description", "(no description)")
            raise TelegramApiError(
                f"Telegram API rejected sendVideo: "
                f"http={http_status} code={tg_error_code} desc={description!r}"
            )
        return payload.get("result")

    def send_document(
        self,
        telegram_user_id: int,
        document: bytes | Any,
        filename: str = "report.xlsx",
        caption: str | None = None,
        reply_markup: dict | None = None,
    ) -> Any:
        data: dict[str, Any] = {"chat_id": telegram_user_id}
        if caption:
            data["caption"] = caption
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup) if isinstance(reply_markup, dict) else reply_markup

        doc_bytes = document.getvalue() if hasattr(document, "getvalue") else document
        files = {
            "document": (
                filename,
                doc_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }
        try:
            response = self.client.post(f"{self.base_url}/sendDocument", data=data, files=files)
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramApiError("Telegram API request failed: sendDocument") from exc
        if not payload.get("ok"):
            http_status = response.status_code
            tg_error_code = payload.get("error_code", "?")
            description = payload.get("description", "(no description)")
            raise TelegramApiError(
                f"Telegram API rejected sendDocument: "
                f"http={http_status} code={tg_error_code} desc={description!r}"
            )
        return payload.get("result")

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> Any:
        data: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            data["reply_markup"] = reply_markup
        try:
            return self._call("editMessageText", data)
        except TelegramApiError as exc:
            if "message is not modified" in str(exc).lower():
                return None
            raise

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> Any:
        data: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            data["text"] = text
        return self._call("answerCallbackQuery", data)

    def get_updates(self, offset: int | None = None) -> list[dict[str, Any]]:
        """Long-poll Telegram for updates.

        The Telegram `timeout` parameter tells the server to hold the connection
        open for up to `telegram_poll_timeout_seconds` before returning an empty
        list.  The httpx read timeout must be strictly larger than that.

        We add a 15-second margin above the Telegram poll window.  With the
        default TELEGRAM_POLL_TIMEOUT_SECONDS=25 that gives a 40-second read
        deadline — comfortably above the 25-second Telegram hold.

        A ReadTimeout is treated as an empty result (no updates arrived) so
        the polling loop continues normally without logging a failure.
        """
        poll_timeout = self.settings.telegram_poll_timeout_seconds
        data: dict[str, Any] = {
            "timeout": poll_timeout,
            "allowed_updates": ["message", "callback_query", "my_chat_member"],
        }
        if offset is not None:
            data["offset"] = offset
        # Per-call timeout: short connect/write/pool, generous read.
        call_timeout = httpx.Timeout(
            connect=10,
            read=poll_timeout + 15,
            write=10,
            pool=10,
        )
        try:
            response = self.client.post(f"{self.base_url}/getUpdates", json=data, timeout=call_timeout)
            payload = response.json()
        except httpx.ReadTimeout:
            # Normal long-poll expiration with no updates is not an error.
            return []
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramApiError("Telegram polling failed") from exc
        if not payload.get("ok"):
            raise TelegramApiError(f"Telegram polling was rejected: {payload.get('description')}")
        return payload.get("result") or []

    def set_my_commands(self, commands: list[dict[str, str]], scope: dict[str, Any] | None = None) -> bool:
        data: dict[str, Any] = {"commands": commands}
        if scope:
            data["scope"] = scope
        return bool(self._call("setMyCommands", data))

    def get_my_commands(self, scope: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        data: dict[str, Any] = {}
        if scope:
            data["scope"] = scope
        return self._call("getMyCommands", data) or []

    def set_chat_menu_button(self, chat_id: int | None = None, menu_button: dict[str, Any] | None = None) -> bool:
        data: dict[str, Any] = {"menu_button": menu_button or {"type": "commands"}}
        if chat_id is not None:
            data["chat_id"] = chat_id
        return bool(self._call("setChatMenuButton", data))

    def get_chat_menu_button(self, chat_id: int | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if chat_id is not None:
            data["chat_id"] = chat_id
        return self._call("getChatMenuButton", data) or {}


_cached_bot_username: str | None = None


def get_bot_username(settings: Any, client: Any | None = None) -> str:
    """Retrieve the canonical Telegram bot username.

    Precedence:
    1. settings.telegram_bot_username (if configured and not purely numeric)
    2. Cached in-memory username
    3. Live Telegram getMe query via client or new TelegramClient
    4. Fallback safe default: 'SubZonemarket_bot' (NEVER a numeric token prefix)
    """
    global _cached_bot_username

    configured = getattr(settings, "telegram_bot_username", "") or ""
    if isinstance(configured, str):
        configured = configured.strip().lstrip("@")
        if configured and not configured.isdigit():
            return configured

    if _cached_bot_username and not _cached_bot_username.isdigit():
        return _cached_bot_username

    token = getattr(settings, "telegram_bot_token", "") or ""
    if token:
        try:
            tg = client or TelegramClient(settings)
            me = tg.get_me()
            if isinstance(me, dict):
                uname = me.get("username")
                if uname and isinstance(uname, str) and not uname.isdigit():
                    _cached_bot_username = uname.strip().lstrip("@")
                    return _cached_bot_username
        except Exception:
            pass

    return "SubZonemarket_bot"


def configure_bot_commands(settings: Settings, client: TelegramClient | None = None) -> dict[str, Any]:
    """Bootstrap function to configure Telegram command menus and chat menu button.

    Executed once during application startup (not inside the polling loop).
    1. Registers default public commands for normal customers.
    2. Registers admin commands for each configured admin in ADMIN_TELEGRAM_IDS.
    3. Configures the default chat Menu Button to open the command menu.
    """
    if not settings.telegram_bot_token:
        return {
            "configured": False,
            "public_commands_registered": False,
            "admin_commands_registered": False,
            "admin_scopes_count": 0,
            "menu_button_configured": False,
            "errors": ["No bot token configured"],
        }

    tg_client = client or TelegramClient(settings)
    report: dict[str, Any] = {
        "configured": True,
        "public_commands_registered": False,
        "admin_commands_registered": False,
        "admin_scopes_count": 0,
        "menu_button_configured": False,
        "errors": [],
    }

    # 1. Register Public Commands (Default Scope)
    try:
        tg_client.set_my_commands(PUBLIC_BOT_COMMANDS, scope={"type": "default"})
        report["public_commands_registered"] = True
    except Exception as exc:
        logger.warning("telegram_public_commands_registration_failed: %s", exc)
        report["errors"].append(f"Public commands: {exc}")

    # 2. Register Admin Commands for each admin Telegram ID
    admin_ids = settings.admin_telegram_ids or []
    admin_success = 0
    for admin_id in admin_ids:
        try:
            tg_client.set_my_commands(
                ADMIN_BOT_COMMANDS,
                scope={"type": "chat", "chat_id": admin_id},
            )
            admin_success += 1
        except Exception as exc:
            logger.warning("telegram_admin_commands_registration_failed for %s: %s", admin_id, exc)
            report["errors"].append(f"Admin command scope for {admin_id}: {exc}")

    report["admin_commands_registered"] = (admin_success == len(admin_ids)) if admin_ids else False
    report["admin_scopes_count"] = admin_success

    # 3. Configure Chat Menu Button (Default: Mini App if configured/derivable, else commands menu)
    miniapp_url = settings.get_effective_miniapp_url()
    try:
        if miniapp_url:
            tg_client.set_chat_menu_button(
                menu_button={
                    "type": "web_app",
                    "text": "Store",
                    "web_app": {"url": miniapp_url},
                }
            )
        else:
            tg_client.set_chat_menu_button(menu_button={"type": "commands"})
        report["menu_button_configured"] = True
    except Exception as exc:
        logger.warning("telegram_menu_button_configuration_failed: %s", exc)
        report["errors"].append(f"Menu button: {exc}")

    return report


def resolve_miniapp_button_url(url: str, miniapp_base: str | None) -> str:
    """
    Resolve a button target URL into a direct Mini App destination URL if a Mini App base URL
    is available and the target is a recognized deep link (e.g., prod_42, referral, wallet, etc.).
    """
    if not url or not miniapp_base:
        return url
    clean_url = url.strip()

    # 1. Product deep link: ?start=prod_123 or ?startapp=prod_123
    m_prod = re.search(r"[?&](?:start|startapp)=prod_(\d+)", clean_url)
    if m_prod:
        sep = "&" if "?" in miniapp_base else "?"
        return f"{miniapp_base}{sep}product_id={m_prod.group(1)}"

    # 2. Preset destinations: ?start=referral or ?startapp=referral
    dest_map = {
        "store": miniapp_base,
        "market": miniapp_base,
        "orders": f"{miniapp_base}/orders",
        "myorders": f"{miniapp_base}/orders",
        "wallet": f"{miniapp_base}/wallet",
        "luck": f"{miniapp_base}/luck",
        "arena": f"{miniapp_base}/luck",
        "luckarena": f"{miniapp_base}/luck",
        "giveaways": f"{miniapp_base}/giveaways",
        "giveaway": f"{miniapp_base}/giveaways",
        "offers": f"{miniapp_base}/campaigns",
        "promotions": f"{miniapp_base}/campaigns",
        "campaigns": f"{miniapp_base}/campaigns",
        "redeem": f"{miniapp_base}/account?tab=rewards&action=redeem",
        "promocode": f"{miniapp_base}/account?tab=rewards&action=redeem",
        "code": f"{miniapp_base}/account?tab=rewards&action=redeem",
        "referral": f"{miniapp_base}/account?tab=referral",
        "referrals": f"{miniapp_base}/account?tab=referral",
        "invite": f"{miniapp_base}/account?tab=referral",
        "share": f"{miniapp_base}/account?tab=referral",
        "tickets": f"{miniapp_base}/tickets",
        "mytickets": f"{miniapp_base}/tickets",
        "account": f"{miniapp_base}/account?tab=account",
        "profile": f"{miniapp_base}/account?tab=account",
    }
    m_dest = re.search(r"[?&](?:start|startapp)=([a-zA-Z0-9_]+)", clean_url)
    if m_dest:
        dest_key = m_dest.group(1).lower()
        if dest_key in dest_map:
            return dest_map[dest_key]

    return clean_url


def build_miniapp_or_url_button(
    text: str,
    url: str,
    miniapp_base: str | None = None,
) -> dict[str, Any]:
    """
    Construct an inline keyboard button object. If the resolved URL points to the web app
    (HTTPS and not t.me), it opens directly inside Telegram as a web_app button.
    Otherwise, it is rendered as a standard external URL button.
    """
    clean_text = text.strip()
    clean_url = resolve_miniapp_button_url(url.strip(), miniapp_base)
    if clean_url.startswith("https://") and not clean_url.startswith("https://t.me/"):
        return {"text": clean_text, "web_app": {"url": clean_url}}
    return {"text": clean_text, "url": clean_url}


def keyboard(rows: list[list[Any]]) -> dict[str, list[list[dict[str, Any]]]]:
    built_rows: list[list[dict[str, Any]]] = []
    for row in rows:
        built_row: list[dict[str, Any]] = []
        for btn in row:
            if isinstance(btn, dict):
                built_row.append(btn)
            elif isinstance(btn, tuple):
                text = btn[0]
                data = btn[1]
                btn_dict: dict[str, Any] = {"text": text, "callback_data": data}
                if len(btn) >= 3 and btn[2]:
                    btn_dict["icon_custom_emoji_id"] = str(btn[2])
                built_row.append(btn_dict)
        built_rows.append(built_row)
    return {"inline_keyboard": built_rows}


class TelegramBot:
    def __init__(self, settings: Settings, client: TelegramClient, db_factory: Any | None = None) -> None:
        self.settings = settings
        self.client = client
        self.db_factory = db_factory or SessionLocal
        self._admin_states = TelegramStateManager(
            "telegram:state:admin",
            default_ttl=ADMIN_STATE_TTL_SECONDS,
            redis_client=get_redis_client(self.settings.redis_url),
        )
        self._user_states = TelegramStateManager(
            "telegram:state:user",
            default_ttl=300,
            redis_client=get_redis_client(self.settings.redis_url),
        )
        # Authoritative Redis-backed cooldown guard with graceful in-memory fallback.
        # Enforces PROMO_GIVEAWAY_COOLDOWN_SECONDS between back-to-back redemptions.
        self._giveaway_promo_cooldowns = GiveawayPromoCooldownManager(
            cooldown_seconds=PROMO_GIVEAWAY_COOLDOWN_SECONDS,
            redis_client=get_redis_client(self.settings.redis_url),
        )

    def handle_update(self, update: dict[str, Any]) -> None:
        if update.get("my_chat_member"):
            self._handle_my_chat_member(update["my_chat_member"])
            return
        if update.get("callback_query"):
            self._handle_callback(update["callback_query"])
            return
        message = update.get("message") or {}
        user = message.get("from") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if not chat_id or not user.get("id"):
            return
        db = self.db_factory()
        should_close = (self.db_factory is SessionLocal)
        try:
            orders = OrderService(db, self.settings)
            orders.upsert_user(user["id"], user.get("username"), user.get("first_name"), user.get("last_name"), user.get("language_code"))
            raw_text = str(message.get("text") or "")
            text = raw_text.strip()
            if text.startswith("/"):
                self._handle_command(db, chat_id, user, text)
            elif raw_text:
                self._handle_text(db, chat_id, user, raw_text)
        except CheckoutError as exc:
            self.client.send_message(chat_id, f"⚠️ {exc}", keyboard([[('🛍️ Store', 'store')]]))
        except Exception as exc:
            logger.error(
                "telegram_update_failed: exc_type=%s exc=%s",
                type(exc).__name__,
                str(exc)[:300],
                exc_info=True,
            )
            self.client.send_message(chat_id, "⚠️ Something went wrong. Please try again or contact Support.", keyboard([[self._support_button('📞 Support')]]))
        finally:
            if should_close:
                db.close()

    def _handle_my_chat_member(self, chat_member_updated: dict[str, Any]) -> None:
        """Handle real-time status changes when a user blocks/stops or unblocks the bot."""
        chat = chat_member_updated.get("chat") or {}
        if chat.get("type") != "private":
            return
        tg_user_id = chat.get("id") or (chat_member_updated.get("from") or {}).get("id")
        if not tg_user_id:
            return

        new_status = (chat_member_updated.get("new_chat_member") or {}).get("status")
        db = self.db_factory()
        should_close = (self.db_factory is SessionLocal)
        try:
            user = db.scalar(select(User).where(User.telegram_user_id == tg_user_id))
            if user:
                if new_status == "kicked":
                    user.is_bot_blocked = True
                    user.blocked_at = utc_now()
                    db.commit()
                    logger.info("user_bot_blocked: user_id=%s tg_id=%s", user.id, tg_user_id)
                elif new_status in ("member", "administrator", "creator"):
                    user.is_bot_blocked = False
                    user.blocked_at = None
                    db.commit()
                    logger.info("user_bot_unblocked: user_id=%s tg_id=%s", user.id, tg_user_id)
        except Exception as exc:
            logger.error("handle_my_chat_member_failed: tg_user_id=%s exc=%s", tg_user_id, exc, exc_info=True)
            db.rollback()
        finally:
            if should_close:
                db.close()

    def _support_url(self) -> str | None:
        raw = (self.settings.support_username or "").strip()
        handle = raw.lstrip("@")
        return f"https://t.me/{handle}" if handle else None

    def _support_button(self, text: str = "📞 Support") -> dict[str, str] | tuple[str, str]:
        url = self._support_url()
        if url:
            return {"text": text, "url": url}
        return (text, "support")

    def _is_admin(self, telegram_user_id: int) -> bool:
        raw_ids = self.settings.admin_telegram_ids or []
        if isinstance(raw_ids, str):
            admin_ids = [int(x.strip()) for x in raw_ids.split(",") if x.strip().isdigit()]
        elif isinstance(raw_ids, (list, set, tuple)):
            admin_ids = [int(x) for x in raw_ids if str(x).strip().lstrip("-").isdigit()]
        else:
            admin_ids = []
        result = telegram_user_id in admin_ids
        logger.debug(
            "ADMIN_AUTH_CHECK user_id=%s is_admin=%s configured_admin_count=%s",
            telegram_user_id,
            result,
            len(admin_ids),
        )
        return result

    def _get_user_lang(self, db: Any | None, chat_id: int, user: dict | None = None) -> str:
        if user and user.get("language_code"):
            return resolve_lang(user["language_code"])
        if db is not None:
            lang_code = db.scalar(select(User.language_code).where(User.telegram_user_id == chat_id))
            if lang_code:
                return resolve_lang(lang_code)
        return "en"

    def _maybe_send_new_user_welcome(self, db: Any, chat_id: int, user: dict) -> None:
        """Deliver configurable welcome message to eligible first-time bot users.

        Safe against duplicate delivery, concurrent requests, and delivery failures.
        Does NOT block or abort existing /start flow if sending fails.
        """
        try:
            from .services.welcome_service import WelcomeService
            svc = WelcomeService(db)
            svc.maybe_send_welcome(
                chat_id=chat_id,
                user_dict=user,
                client=self.client,
                settings=self.settings,
            )
        except Exception as exc:
            logger.error(
                "new_user_welcome_hook_failed: chat_id=%s user_id=%s exc=%s",
                chat_id,
                user.get("id"),
                exc,
                exc_info=True,
            )

    def _handle_command(self, db, chat_id: int, user: dict, text: str) -> None:
        uid = user["id"]
        parts = text.split()
        cmd = parts[0].lower() if parts else ""

        # Invalidate any lingering admin price state upon receiving any command other than price commands
        if cmd not in {"/changeprice", "/setprice"}:
            self._admin_states.pop(uid, None)

        # Clear any pending user conversational state upon command navigation
        self._user_states.pop(uid, None)

        # Any command navigation abandons any active checkout session so the user starts fresh
        self._abandon_active_checkout_session(db, uid)

        # --- Customer navigation commands ---
        if cmd in {"/market", "/app"}:
            self._show_market_miniapp(chat_id, db, user=user)
        elif cmd in {"/start", "/store", "/menu", "/home", "/cancel"}:
            if cmd == "/start":
                self._maybe_send_new_user_welcome(db, chat_id, user)
                if len(parts) > 1 and parts[1].startswith("ref_"):
                    self._handle_referral_start(db, chat_id, user, parts[1])
                elif len(parts) > 1 and (parts[1].startswith("prod_") or parts[1].startswith("product_")):
                    clean_id = parts[1].split("_", 1)[1]
                    if clean_id.isdigit():
                        self._show_deep_link_product(chat_id, db, int(clean_id), user=user)
                    else:
                        self._show_store(chat_id, db, user=user)
                elif len(parts) > 1:
                    sub_cmd = parts[1].strip().lower()
                    if sub_cmd in {"referral", "referrals", "invite", "share"}:
                        self._show_referral_hub(chat_id, db, user)
                    elif sub_cmd in {"wallet"}:
                        self._show_wallet(chat_id, db, user)
                    elif sub_cmd in {"orders", "myorders"}:
                        self._show_orders(chat_id, db, uid)
                    elif sub_cmd in {"tickets", "mytickets"}:
                        self._show_tickets(chat_id, db, user)
                    elif sub_cmd in {"luck", "arena", "luckarena"}:
                        self._show_luck(chat_id, db, user)
                    elif sub_cmd in {"offers", "promotions", "campaigns"}:
                        self._show_offers(chat_id, db=db)
                    elif sub_cmd in {"giveaways", "giveaway"}:
                        self._show_giveaways(chat_id, db=db)
                    elif sub_cmd in {"redeem", "promocode"}:
                        self._prompt_promocode_redemption(chat_id, user)
                    elif sub_cmd in {"account", "profile"}:
                        self._show_account(chat_id, db, user)
                    elif sub_cmd in {"support", "help"}:
                        self._show_support(chat_id)
                    else:
                        self._show_store(chat_id, db, user=user)
                else:
                    self._show_store(chat_id, db, user=user)
            else:
                self._show_store(chat_id, db, user=user)
        elif cmd in {"/orders", "/myorders"}:
            self._show_orders(chat_id, db, uid)
        elif cmd == "/payments":
            self._show_payments(chat_id)
        elif cmd == "/wallet":
            self._show_wallet(chat_id, db, user)
        elif cmd in {"/tickets", "/mytickets"}:
            self._show_tickets(chat_id, db, user)
        elif cmd in {"/luck", "/arena", "/luckarena"}:
            self._show_luck(chat_id, db, user)
        elif cmd in {"/offers", "/promotions"}:
            self._show_offers(chat_id, db=db)
        elif cmd in {"/giveaways", "/giveaway"}:
            self._show_giveaways(chat_id, db=db)
        elif cmd in {"/redeem", "/promocode", "/code"}:
            if len(parts) > 1:
                self._handle_promocode_redemption(db, chat_id, user, parts[1])
            else:
                self._prompt_promocode_redemption(chat_id, user)
        elif cmd in {"/referral", "/referrals", "/invite", "/share"}:
            self._show_referral_hub(chat_id, db, user)
        elif cmd in {"/account", "/profile"}:
            self._show_account(chat_id, db, user)
        elif cmd in {"/support", "/help"}:
            self._show_support(chat_id)

        # --- Admin commands ---
        elif cmd == "/admin" and self._is_admin(uid):
            self._show_admin_menu(chat_id, admin_uid=uid)
        elif cmd in {"/dashboard", "/admin_dashboard"} and self._is_admin(uid):
            db_ticket = self.db_factory()
            try:
                from .services.admin_auth import create_telegram_login_ticket
                _rec, _raw_ticket, _login_url = create_telegram_login_ticket(
                    db=db_ticket,
                    telegram_user_id=uid,
                    settings=self.settings,
                )
                base_url = self.settings.admin_dashboard_url.rstrip("/")
                web_app_url = f"{base_url}/telegram-auth?ticket={_raw_ticket}"
                self.client.send_message(
                    chat_id,
                    "🖥 <b>لوحة التحكم</b>\n\nاضغط على الزر أدناه لفتح لوحة التحكم مباشرة داخل تليجرام:\n(الرابط صالح لمرة واحدة لمدة 90 ثانية)",
                    keyboard([[{"text": "🚀 فتح لوحة التحكم", "web_app": {"url": web_app_url}}], [("◀️ رجوع", "admin_menu")]]),
                )
            except Exception as exc:
                self.client.send_message(chat_id, f"⚠️ تعذر إنشاء رابط الدخول: {exc}")
            finally:
                db_ticket.close()
        elif cmd in {"/catmgr", "/catalogs", "/catalog"} and self._is_admin(uid):
            self._render_catmgr_providers(chat_id, db)
        elif cmd == "/reorder" and self._is_admin(uid):
            self._render_admin_reorder_list(chat_id, db, 1)

        # --- Admin pricing and catalog commands ---
        elif cmd == "/pricing" and self._is_admin(uid):
            self._render_pricing_settings(chat_id, db)
        elif cmd == "/setmarkup" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /setmarkup <percent>\nExample: /setmarkup 20")
                return
            try:
                value = Decimal(parts[1])
            except Exception:
                self.client.send_message(chat_id, "Invalid value. Use a decimal number (e.g. 20 or 15.5).")
                return
            try:
                PricingSettingsService(db).update(uid, markup_percent=value, settings=self.settings)
                self.client.send_message(chat_id, f"✅ Default markup set to {value}%\n\nFuture catalog sync will use this markup. Historical orders are unchanged.")
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/setminprofit" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /setminprofit <egp>\nExample: /setminprofit 50")
                return
            try:
                value = Decimal(parts[1])
            except Exception:
                self.client.send_message(chat_id, "Invalid value. Use a decimal number (e.g. 50).")
                return
            try:
                PricingSettingsService(db).update(uid, min_profit_egp=value, settings=self.settings)
                self.client.send_message(chat_id, f"✅ Minimum profit set to {value} EGP\n\nProducts priced below this profit will be blocked from checkout. Historical orders are unchanged.")
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/setgatewayfee" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /setgatewayfee <percent>\nExample: /setgatewayfee 2")
                return
            try:
                value = Decimal(parts[1])
            except Exception:
                self.client.send_message(chat_id, "Invalid value. Use a decimal number (e.g. 2 or 2.5).")
                return
            try:
                PricingSettingsService(db).update(uid, gateway_fee_percent=value, settings=self.settings)
                self.client.send_message(chat_id, f"✅ ESTIMATED gateway fee set to {value}%\n\n⚠️ This is an operational ESTIMATE. The Sha7nawy API does not publish an official fee rate. Historical orders are unchanged.")
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/setriskreserve" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /setriskreserve <egp>\nExample: /setriskreserve 5")
                return
            try:
                value = Decimal(parts[1])
            except Exception:
                self.client.send_message(chat_id, "Invalid value. Use a decimal number (e.g. 0 or 5).")
                return
            try:
                PricingSettingsService(db).update(uid, risk_reserve_egp=value, settings=self.settings)
                self.client.send_message(chat_id, f"✅ Risk reserve set to {value} EGP per unit\n\nFuture pricing will include this reserve. Historical orders are unchanged.")
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/setprice" and self._is_admin(uid):
            if len(parts) != 3:
                self.client.send_message(chat_id, "Usage: /setprice <product_id> <price_egp>")
                return
            try:
                pid, price = int(parts[1]), Decimal(parts[2])
            except (ValueError, TypeError):
                self.client.send_message(chat_id, "Invalid product_id or price. Use integers/decimals.")
                return
            catalog = CatalogService(db, InsightXProvider(self.settings), self.settings)
            try:
                product, bd = catalog.set_price_override(pid, price)
                self.client.send_message(
                    chat_id,
                    f"✅ Price override set\n\n"
                    f"Product: {product.name}\n"
                    f"Supplier Cost:      {product.supplier_cost} EGP\n"
                    f"Suggested Price:    {product.suggested_price or 'N/A'} EGP\n"
                    f"Manual Override:    {price} EGP\n"
                    f"Final Price:        {price} EGP\n"
                    f"Est. Gateway Fee:   {bd.payment_fee} EGP\n"
                    f"Expected Profit:    {bd.actual_profit} EGP"
                )
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/clearprice" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /clearprice <product_id>")
                return
            try:
                pid = int(parts[1])
            except ValueError:
                self.client.send_message(chat_id, "Invalid product_id.")
                return
            catalog = CatalogService(db, InsightXProvider(self.settings), self.settings)
            try:
                product = catalog.clear_price_override(pid)
                final = resolve_final_price(product)
                self.client.send_message(
                    chat_id,
                    f"✅ Override cleared\n\n"
                    f"Product: {product.name}\n"
                    f"Reverted to calculated price: {final} EGP"
                )
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/priceinfo" and self._is_admin(uid):
            if len(parts) != 2:
                self.client.send_message(chat_id, "Usage: /priceinfo <product_id>")
                return
            try:
                pid = int(parts[1])
            except ValueError:
                self.client.send_message(chat_id, "Invalid product_id.")
                return
            catalog = CatalogService(db, InsightXProvider(self.settings), self.settings)
            try:
                info = catalog.get_price_breakdown_for_admin(pid)
                override_line = f"Manual Override:    {info['override_price_egp']} EGP" if info['override_active'] else "Manual Override:    (none — using suggested)"
                profit_ok = "✅" if info['is_profitable'] else "❌"
                supp_avail = "Available" if info.get('supplier_available', True) else "Unavailable"
                store_vis = "Visible" if info.get('store_visible', True) else "Hidden"
                self.client.send_message(
                    chat_id,
                    f"📊 Price Breakdown — #{pid}\n"
                    f"━━━━━━━━━━━━━━\n"
                    f"Product: {info['product_name']}\n"
                    f"Supplier Avail:     {supp_avail}\n"
                    f"Store Visibility:   {store_vis}\n"
                    f"Supplier Cost:      {info['supplier_cost_egp']} EGP\n"
                    f"Suggested Price:    {info['suggested_price_egp'] or 'N/A'} EGP\n"
                    f"{override_line}\n"
                    f"Final Price:        {info['final_customer_price_egp']} EGP\n"
                    f"Est. Gateway Fee:   {info['estimated_gateway_fee_egp']} EGP ({info['gateway_fee_type']})\n"
                    f"Expected Profit:    {info['expected_profit_egp']} EGP {profit_ok}\n"
                    f"Profit Margin:      {info['profit_margin_pct']}%\n"
                    f"Min Profit Req.:    {info['min_profit_required_egp']} EGP"
                )
            except ValueError as exc:
                self.client.send_message(chat_id, f"⚠️ {exc}")
        elif cmd == "/hideproduct" and self._is_admin(uid):
            if len(parts) == 1:
                self._render_hide_products_list(chat_id, db, page=1)
                return
            elif len(parts) == 2:
                try:
                    pid = int(parts[1])
                except ValueError:
                    self.client.send_message(chat_id, "Invalid product_id. Use an integer ID.")
                    return
                catalog = CatalogService(db, InsightXProvider(self.settings), self.settings)
                try:
                    product, changed = catalog.set_product_visibility(pid, visible=False, admin_telegram_id=uid)
                    if not changed:
                        self.client.send_message(chat_id, f"ℹ️ Product is already hidden.\n\nProduct: {product.name}\nID: {product.id}")
                        return
                    supplier_status = "Available" if product.availability else "Unavailable"
                    self.client.send_message(
                        chat_id,
                        f"🙈 Product Hidden\n\n"
                        f"{product.name}\n\n"
                        f"Customers will no longer see this product in the store.\n\n"
                        f"Supplier availability: {supplier_status}\n"
                        f"Store visibility: Hidden"
                    )
                except ValueError as exc:
                    self.client.send_message(chat_id, f"❌ {exc}")
            else:
                self.client.send_message(chat_id, "Usage: /hideproduct [product_id]\nExample: /hideproduct or /hideproduct 1")
        elif cmd == "/showproduct" and self._is_admin(uid):
            if len(parts) == 1:
                self._render_show_products_list(chat_id, db, page=1)
                return
            elif len(parts) == 2:
                try:
                    pid = int(parts[1])
                except ValueError:
                    self.client.send_message(chat_id, "Invalid product_id. Use an integer ID.")
                    return
                catalog = CatalogService(db, settings=self.settings)
                try:
                    product, changed = catalog.set_product_visibility(pid, visible=True, admin_telegram_id=uid)
                    if not changed:
                        self.client.send_message(chat_id, f"ℹ️ Product is already visible.\n\nProduct: {product.name}\nID: {product.id}")
                        return
                    supplier_status = "Available" if product.availability else "Unavailable"
                    warning = ""
                    if not product.availability:
                        warning = "\n\n⚠️ However, the product is currently unavailable from the supplier, so customers will not be able to purchase it until supplier availability returns."
                    self.client.send_message(
                        chat_id,
                        f"👁️ Product Visible\n\n"
                        f"{product.name}\n\n"
                        f"The product is now allowed to appear in the customer store.{warning}\n\n"
                        f"Supplier availability: {supplier_status}\n"
                        f"Store visibility: Visible"
                    )
                except ValueError as exc:
                    self.client.send_message(chat_id, f"❌ {exc}")
            else:
                self.client.send_message(chat_id, "Usage: /showproduct [product_id]\nExample: /showproduct or /showproduct 1")
        elif cmd in {"/changeprice", "/setprice"} and self._is_admin(uid):
            if len(parts) == 1:
                self._render_price_products_list(chat_id, db, page=1)
                return
            elif len(parts) == 2:
                try:
                    pid = int(parts[1])
                except ValueError:
                    self.client.send_message(chat_id, "Invalid product_id.")
                    return
                self._handle_admin_change_price_click(chat_id, db, pid, uid)
            elif len(parts) == 3:
                try:
                    pid, price = int(parts[1]), Decimal(parts[2])
                except (ValueError, TypeError):
                    self.client.send_message(chat_id, "Invalid product_id or price. Use integers/decimals.")
                    return
                catalog = CatalogService(db, settings=self.settings)
                try:
                    product, bd = catalog.set_price_override(pid, price)
                    self.client.send_message(
                        chat_id,
                        f"✅ Price override set\n\n"
                        f"Product: {product.name}\n"
                        f"Supplier Cost:      {product.supplier_cost} EGP\n"
                        f"Suggested Price:    {product.suggested_price or 'N/A'} EGP\n"
                        f"Manual Override:    {price} EGP\n"
                        f"Final Price:        {price} EGP\n"
                        f"Est. Gateway Fee:   {bd.payment_fee} EGP\n"
                        f"Expected Profit:    {bd.actual_profit} EGP"
                    )
                except ValueError as exc:
                    self.client.send_message(chat_id, f"⚠️ {exc}")
            else:
                self.client.send_message(chat_id, "Usage: /changeprice or /setprice <product_id> <price_egp>")
        elif cmd in {"/reorderproducts", "/reorder"} and self._is_admin(uid):
            self._render_admin_reorder_list(chat_id, db, page=1)
            return
        elif cmd in {"/sync", "/syncall"} and self._is_admin(uid):
            # Usage:
            #   /sync            — sync all configured providers
            #   /sync insightx   — sync InsightX (Provider A) only
            #   /sync reseller   — sync Reseller API (Provider B) only
            #   /sync prodseller — sync ProdSeller (Provider C) only
            raw_slug = parts[1].lower() if len(parts) > 1 else None
            requested_slug = None
            if raw_slug:
                from .providers.registry import normalize_provider_slug
                requested_slug = normalize_provider_slug(raw_slug)
                if requested_slug not in {"insightx", "reseller", "prodseller"}:
                    self.client.send_message(
                        chat_id,
                        "⚠️ Unknown provider.\n\nUsage:\n/sync — all providers\n/sync insightx — Provider A\n/sync reseller — Provider B\n/sync prodseller — Provider C"
                    )
                    return

            # Build list of (Provider row, supplier instance) to sync.
            # Use the already-open db session (from db_factory) — this is
            # critical for testability (in-memory SQLite) and avoids an
            # extra connection.
            providers_to_sync = []
            from sqlalchemy import select as _select
            _prov_query = _select(Provider).where(Provider.is_active.is_(True))
            if requested_slug:
                _prov_query = _prov_query.where(Provider.slug == requested_slug)
            prov_rows = list(db.scalars(_prov_query))

            for prov_row in prov_rows:
                try:
                    supplier_inst = get_supplier_provider(prov_row, self.settings)
                    providers_to_sync.append((prov_row, supplier_inst))
                except RuntimeError:
                    # Not configured — skip silently for all-providers case.
                    if requested_slug:
                        self.client.send_message(
                            chat_id,
                            f"⚠️ Provider {prov_row.slug!r} is not configured.\n\n"
                            "Set the required API key environment variable and restart."
                        )
                        return

            if not providers_to_sync:
                self.client.send_message(
                    chat_id,
                    "⚠️ No configured providers to sync.\n\n"
                    "Set INSIGHTX_API_KEY, RESELLER_API_KEY, or PRODSELLER_API_KEY to enable catalog sync."
                )
                return


            # Run sync for each provider and collect results.
            sync_results = []
            sync_errors = []
            locked = False
            for prov_row, supplier_inst in providers_to_sync:
                catalog = CatalogService(db, supplier_inst, self.settings)
                try:
                    result = catalog.sync(provider_row=prov_row)
                    sync_results.append((prov_row.name, result))
                except CatalogSyncLockedError:
                    # A sync is already in progress — send the canonical message
                    # and stop. Do not report partial results.
                    locked = True
                    break
                except Exception as exc:
                    logger.warning("telegram_catalog_sync_failed: provider=%s exc=%s", prov_row.slug, exc)
                    sync_errors.append(f"[{prov_row.name}] {exc}")

            if locked:
                self.client.send_message(
                    chat_id,
                    "⏳ Catalog sync is already running.\n\nPlease wait for it to finish."
                )
                return

            if not sync_results and sync_errors:
                # All syncs failed
                self.client.send_message(
                    chat_id,
                    f"❌ Catalog Sync Failed\n\n"
                    + "\n".join(sync_errors)
                )
                return

            # Build success message — keep single-provider format for backward compat.
            if len(sync_results) == 1:
                prov_name, result = sync_results[0]
                fee_label = f"{result.gateway_fee_percent}% (estimated)"
                text = (
                    f"🔄 Catalog Sync Complete [{prov_name}]\n\n"
                    f"Products fetched: {result.fetched}\n"
                    f"Products updated: {result.updated}\n"
                    f"Saleable: {result.saleable}\n"
                    f"Unavailable: {result.unavailable}\n\n"
                    "Pricing:\n"
                    f"Markup: {result.markup_value}%\n"
                    f"Minimum Profit: {result.min_profit_egp} EGP\n"
                    f"Gateway Fee: {fee_label}\n"
                    f"Risk Reserve: {result.risk_reserve_egp} EGP\n\n"
                    "Sync completed successfully."
                )
            else:
                lines = ["🔄 Catalog Sync Complete\n"]
                for prov_name, result in sync_results:
                    lines.append(
                        f"[{prov_name}]\n"
                        f"  Fetched: {result.fetched}  Saleable: {result.saleable}"
                        f"  Unavailable: {result.unavailable}"
                    )
                if sync_errors:
                    lines.append("\n⚠️ Errors:")
                    lines.extend(sync_errors)
                text = "\n".join(lines)

            self.client.send_message(chat_id, text)
        elif cmd in {"/export_sales", "/exportsales"} and self._is_admin(uid):
            export_args = parts[1:]
            service = ExcelExportService(db, self.settings)
            try:
                report = service.export_sales_report(export_args)
            except ExportFilterError as exc:
                self.client.send_message(chat_id, str(exc))
                return
            except Exception as exc:
                logger.error(
                    "export_sales_failed admin_id=%s args=%s exc_type=%s exc=%s",
                    uid,
                    export_args,
                    type(exc).__name__,
                    str(exc)[:300],
                    exc_info=True,
                )
                self.client.send_message(
                    chat_id,
                    "⚠️ Failed to generate sales report. Please check server logs or try again later.",
                )
                return

            caption = (
                f"📊 Sales report generated\n\n"
                f"Period: {report['period_label']}\n"
                f"Orders: {report['total_orders']}\n"
                f"Completed: {report['completed_orders']}\n"
                f"Revenue: {report['gross_revenue']} {report['currency']}"
            )
            try:
                self.client.send_document(
                    chat_id,
                    document=report["buffer"],
                    filename=report["filename"],
                    caption=caption,
                )
            except Exception as exc:
                logger.error(
                    "export_sales_send_failed admin_id=%s exc_type=%s exc=%s",
                    uid,
                    type(exc).__name__,
                    str(exc)[:300],
                    exc_info=True,
                )
                self.client.send_message(
                    chat_id,
                    "⚠️ Failed to deliver sales report document via Telegram. Please try again.",
                )
        elif cmd == "/broadcast" and self._is_admin(uid):
            broadcast_args = text[len(parts[0]):].strip() if len(parts) > 1 else ""
            if broadcast_args:
                self._admin_states[uid] = {
                    "action": "broadcast_confirm",
                    "text": broadcast_args,
                    "created_at": time.time(),
                }
                user_count = db.scalar(
                    select(func.count(User.id)).where(User.telegram_user_id.is_not(None))
                ) or 0
                preview_text = (
                    "📢 <b>Broadcast Preview</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"👥 <b>Target Audience:</b> {user_count} registered users\n\n"
                    "📝 <b>Message Preview:</b>\n"
                    "────────────────────\n"
                    f"{broadcast_args}\n"
                    "────────────────────\n\n"
                    "⚠️ <i>Are you sure you want to send this broadcast to all users?</i>"
                )
                self.client.send_message(
                    chat_id,
                    preview_text,
                    reply_markup=keyboard([
                        [("✅ Confirm & Send", "admin:broadcast:confirm"), ("❌ Cancel", "admin_menu")]
                    ])
                )
            else:
                self._admin_states[uid] = {
                    "action": "awaiting_broadcast_text",
                    "created_at": time.time(),
                }
                prompt_text = (
                    "📢 <b>Broadcast Announcement</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "Please send the message you want to broadcast to all customers.\n\n"
                    "💡 <i>You can use standard text or HTML formatting. A confirmation step will appear before sending.</i>"
                )
                self.client.send_message(
                    chat_id,
                    prompt_text,
                    reply_markup=keyboard([[("◀️ Cancel", "admin_menu")]])
                )
        elif cmd in {"/renameproduct", "/rename"} and self._is_admin(uid):
            if len(parts) > 1 and parts[1].isdigit():
                pid = int(parts[1])
                product = db.get(Product, pid)
                if product is None:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Product with ID {pid} not found.",
                        keyboard([[('◀️ Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]])
                    )
                else:
                    slug = product.provider.slug if product.provider else "insightx"
                    self._handle_catmgr_rename_prompt(chat_id, db, pid, slug, 1, uid)
            else:
                self.client.send_message(
                    chat_id,
                    "✏️ <b>Rename Product</b>\n\n"
                    "Usage: <code>/renameproduct &lt;product_id&gt;</code>\n\n"
                    "Or open 📦 <b>Catalog</b> from the Admin Menu to select a product to rename.",
                    keyboard([[('📦 Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]])
                )
        else:
            self._show_store(chat_id, db)

    # ---------------------------------------------------------------------------
    # Phase 5B — Admin Provider Catalog Management
    # ---------------------------------------------------------------------------

    @staticmethod
    def _catmgr_product_type(product: Product) -> str:
        """Extract product type string safely from product_metadata.

        Returns 'team_invite', 'cdk', 'supplier_api', or 'unknown'.
        Never accesses credentials or raw supplier secrets.
        """
        meta = product.product_metadata or {}
        raw  = meta.get("supplier_raw") or {}
        return str(raw.get("reseller_product_type") or "cdk").lower()

    @staticmethod
    def _catmgr_status_icon(product: Product, ptype: str) -> str:
        """Return a compact status indicator for admin product list rows.

        Combines visibility, availability, and type so no state is hidden:
          hidden + team_invite + unavailable  -> 🔒⚠️
          hidden + team_invite + available    -> 🔒
          hidden + other      + unavailable   -> 🙈⚠️
          hidden + other      + available     -> 🙈
          visible + unavailable (any type)    -> ⚠️
          visible + available  (any type)     -> ✅
        """
        if not product.store_visible:
            base = "🔒" if ptype == "team_invite" else "🙈"
            return base + "⚠️" if not product.availability else base
        if not product.availability:
            return "⚠️"
        return "✅"

    def _catmgr_resolve(self, db, product_id: int, slug: str) -> tuple["Product | None", "Provider | None"]:
        """Load product and verify server-side that it belongs to the provider
        identified by `slug`.  The slug from the callback is NEVER trusted as
        authorisation alone — the product's actual provider_id is always checked.

        Returns (None, None) on any failure (unknown slug, unknown product, or
        ownership mismatch).  Caller must treat None as a stale/forged callback.
        """
        prov = db.scalar(
            select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True))
        )
        if prov is None:
            return None, None
        product = db.get(Product, product_id)
        if product is None or product.provider_id != prov.id:
            return None, None
        return product, prov

    def _extract_product_cost_usdt(self, db, product: Product) -> Decimal | None:
        """Extract the unit supplier acquisition cost in USDT if available."""
        return SupplierCapacityService(db, self.settings).extract_supplier_cost_usdt(product)


    def _render_catmgr_providers(self, chat_id: int, db, message_id: int | None = None) -> None:
        """Provider selection screen — shows every active provider with product count and global store reorder."""
        providers = list(
            db.scalars(select(Provider).where(Provider.is_active.is_(True)).order_by(Provider.id))
        )
        if not providers:
            self._send_or_edit(
                chat_id, message_id,
                "📦 Catalog Manager\n\n⚠️ No active providers found.",
                keyboard([[('◀️ Admin Menu', 'admin_menu')]])
            )
            return

        rows: list[list[Any]] = []
        rows.append([('🔢 Reorder Store Catalog (Mixed)', 'admin:reorder:1')])
        for prov in providers:
            cnt = db.scalar(
                select(func.count()).select_from(Product).where(Product.provider_id == prov.id)
            )
            rows.append([(f"🏪 {prov.name} ({cnt} prods)", f"admin:catmgr_menu:{prov.slug}")])

        rows.append([('◀️ Admin Menu', 'admin_menu')])
        self._send_or_edit(
            chat_id, message_id,
            "📦 Catalog Manager\n━━━━━━━━━━━━━━━━━━━━\nReorder the mixed store catalog or manage by provider:",
            keyboard(rows)
        )

    def _render_catmgr_product_list(
        self,
        chat_id: int,
        db,
        slug: str,
        page: int = 1,
        message_id: int | None = None,
    ) -> None:
        """Paginated product list for one provider — includes all products
        (visible, hidden, unavailable).  Does NOT filter by store_visible or
        availability so the admin sees the complete provider catalog.
        """
        prov = db.scalar(
            select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True))
        )
        if prov is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Unknown or inactive provider.\n\nPlease choose a valid provider.",
                keyboard([[('◀️ Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]])
            )
            return

        # Load ALL products for this provider — one query, no N+1.
        # Order: visible first (for UX), then by name for deterministic paging.
        all_products = list(
            db.scalars(
                select(Product)
                .where(Product.provider_id == prov.id, Product.is_active.is_(True))
                .order_by(Product.store_visible.desc(), Product.name.asc())
            )
        )

        if not all_products:
            self._send_or_edit(
                chat_id, message_id,
                f"📦 {prov.name}\n\nNo products found for this provider.",
                keyboard([[('◀️ Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]])
            )
            return

        total_items  = len(all_products)
        total_pages  = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page         = max(1, min(page, total_pages))
        page_items   = all_products[(page - 1) * ADMIN_PAGE_SIZE : page * ADMIN_PAGE_SIZE]

        rows: list[list[Any]] = []
        for prod in page_items:
            ptype  = self._catmgr_product_type(prod)
            icon   = self._catmgr_status_icon(prod, ptype)
            price  = resolve_final_price(prod)
            label  = f"{icon} {prod.name} — {price} {prod.currency}"
            rows.append([(label, f"admin:catmgr_prod:{prod.id}:{slug}:{page}")])

        # Pagination row
        if total_pages > 1:
            prev_btn = ('◀️', f'admin:catmgr:{slug}:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'admin:catmgr:{slug}:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('◀️ Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')])

        visible_count   = sum(1 for p in all_products if p.store_visible and p.availability)
        hidden_count    = sum(1 for p in all_products if not p.store_visible)
        unavail_count   = sum(1 for p in all_products if p.store_visible and not p.availability)
        legend = (
            f"📦 {prov.name}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"✅ {visible_count} buyable  "
            f"⚠️ {unavail_count} unavailable  "
            f"🙈/🔒 {hidden_count} hidden\n\n"
            f"Tap a product to manage:"
        )
        self._send_or_edit(chat_id, message_id, legend, keyboard(rows))

    def _render_catmgr_product_detail(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        message_id: int | None = None,
    ) -> None:
        """Product detail screen with publish/unpublish action button.

        Only displays safe product fields — no API keys, no customer data,
        no raw supplier payloads.
        """
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product not found or provider mismatch.\n\nThe catalog may have changed. Please go back and try again.",
                keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
            )
            return

        ptype   = self._catmgr_product_type(product)
        icon    = self._catmgr_status_icon(product, ptype)
        price   = resolve_final_price(product)
        synced  = (
            product.last_synced_at.strftime("%Y-%m-%d %H:%M UTC")
            if product.last_synced_at else "never"
        )
        avail_label   = "✅ Yes" if product.availability else "⚠️ No (supplier unavailable)"
        visible_label = "✅ Published" if product.store_visible else "🙈 Hidden"
        type_display  = ptype
        if ptype == "team_invite":
            type_display = "team_invite 🔒 (requires buyer inputs)"

        is_customized = bool(product.custom_name and product.custom_name.strip())
        if is_customized:
            name_section = f"Name:       {product.display_name} ✏️ (Customized)\nOriginal:   {product.name}"
        else:
            name_section = f"Name:       {product.name}"

        is_price_overridden = product.customer_price_override_egp is not None
        if is_price_overridden:
            price_section = f"Price:      {price} {product.currency} 💰 (Manual Override)\nSuggested:  {product.suggested_price or 'N/A'} {product.currency}"
        else:
            price_section = f"Price:      {price} {product.currency}"

        text = (
            f"📦 Product Detail\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"{name_section}\n"
            f"Provider:   {prov.name}\n"
            f"Type:       {type_display}\n"
            f"{price_section}\n"
            f"Avail:      {avail_label}\n"
            f"Visible:    {visible_label}\n"
            f"Synced:     {synced}"
        )

        action_rows: list[list[Any]] = []
        name_btn_row = [('✏️ Rename Product', f'admin:catmgr_rename:{product.id}:{slug}:{page}')]
        if is_customized:
            name_btn_row.append(('🔄 Reset Name', f'admin:catmgr_resetname:{product.id}:{slug}:{page}'))
        action_rows.append(name_btn_row)

        price_btn_row = [('💰 Change Price', f'admin:catmgr_prod_price:{product.id}:{slug}:{page}')]
        if is_price_overridden:
            price_btn_row.append(('🔄 Reset Price', f'admin:catmgr_prod_resetprice:{product.id}:{slug}:{page}'))
        action_rows.append(price_btn_row)

        if not product.store_visible:
            action_rows.append([('👁 Publish to Store', f'admin:catmgr_pub:{product.id}:{slug}:{page}')])
        else:
            action_rows.append([('🙈 Remove from Store', f'admin:catmgr_hide:{product.id}:{slug}:{page}')])
        action_rows.append([('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Admin Menu', 'admin_menu')])

        self._send_or_edit(chat_id, message_id, text, keyboard(action_rows))

    def _handle_catmgr_prod_price_prompt(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Prompt admin to enter a new selling price for a product from the product detail view."""
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product not found or provider mismatch.\n\nThe catalog may have changed.",
                keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
            )
            return

        current_price = resolve_final_price(product)
        cost_usdt = self._extract_product_cost_usdt(db, product)
        self._admin_states[admin_user_id] = {
            "action": "awaiting_price_input",
            "product_id": product.id,
            "product_name": product.display_name,
            "current_price": current_price,
            "currency": product.currency,
            "cost_usdt": cost_usdt,
            "slug": slug,
            "page": page,
            "from_prod_detail": True,
            "chat_id": chat_id,
            "message_id": message_id,
            "created_at": time.time(),
        }
        cost_line = f"Supplier Cost:  <b>{cost_usdt} USDT</b>\n" if cost_usdt is not None else f"Supplier Cost:  <b>{product.supplier_cost} {product.currency}</b>\n"
        suggested_line = f"Suggested Price: <b>{product.suggested_price or current_price} {product.currency}</b>\n" if product.suggested_price else ""
        text = (
            f"💰 <b>Change Product Price</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Product: <b>{product.display_name}</b>\n"
            f"Current Price:  <b>{current_price} {product.currency}</b>\n"
            f"{cost_line}"
            f"{suggested_line}\n"
            f"Please send the new selling price in {product.currency}:\n\n"
            f"💡 <i>Example: 1500 or 1499.50</i>"
        )
        cancel_cb = f"admin:catmgr_prod:{product.id}:{slug}:{page}"
        self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Cancel', cancel_cb)]]))

    def _handle_catmgr_prod_reset_price(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Reset a product's price override back to canonical/suggested default."""
        catalog = CatalogService(db, settings=self.settings)
        try:
            catalog.clear_price_override(product_id)
        except Exception as exc:
            logger.error("clear_price_override_failed product_id=%s exc=%s", product_id, exc, exc_info=True)

        self._admin_states.pop(admin_user_id, None)
        self._render_catmgr_product_detail(chat_id, db, product_id, slug, page, message_id)

    def _handle_catmgr_rename_prompt(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Prompt admin to enter a new presentation name for a product."""
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product not found or provider mismatch.\n\nThe catalog may have changed.",
                keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
            )
            return

        self._admin_states[admin_user_id] = {
            "action": "awaiting_product_name_input",
            "product_id": product.id,
            "slug": slug,
            "page": page,
            "created_at": time.time(),
        }

        cancel_cb = f"admin:catmgr_prod:{product.id}:{slug}:{page}" if slug else "admin:catmgr"
        prompt_text = (
            f"✏️ <b>Rename Product</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Current Name:  <b>{product.display_name}</b>\n"
            f"Original Name: {product.name}\n\n"
            f"Please send the new presentation name for this product:\n\n"
            f"💡 <i>Maximum 255 characters.</i>"
        )
        self._send_or_edit(chat_id, message_id, prompt_text, keyboard([[('◀️ Cancel', cancel_cb)]]))

    def _handle_catmgr_reset_name(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Reset a product's custom presentation name back to canonical default."""
        catalog = CatalogService(db, settings=self.settings)
        try:
            catalog.reset_product_name(product_id, admin_telegram_id=admin_user_id)
        except Exception as exc:
            logger.error("reset_product_name_failed product_id=%s exc=%s", product_id, exc, exc_info=True)

        self._admin_states.pop(admin_user_id, None)
        self._render_catmgr_product_detail(chat_id, db, product_id, slug, page, message_id)

    def _handle_catmgr_rename_confirm_click(
        self,
        chat_id: int,
        db,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Execute the product rename after explicit admin confirmation."""
        state = self._admin_states.pop(admin_user_id, None)
        if not state or state.get("action") != "confirm_product_rename" or not state.get("product_id") or not state.get("proposed_name"):
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product rename session expired or invalid. Please try again.",
                keyboard([[('◀️ Catalog', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]])
            )
            return

        pid = state["product_id"]
        proposed_name = state["proposed_name"]
        slug = state.get("slug", "")
        page = state.get("page", 1)

        catalog = CatalogService(db, settings=self.settings)
        try:
            product = catalog.rename_product(pid, proposed_name, admin_telegram_id=admin_user_id)
            if not slug and product.provider:
                slug = product.provider.slug
            success_text = (
                f"✅ <b>Product Renamed Successfully!</b>\n\n"
                f"New Name: <b>{product.display_name}</b>\n"
                f"Original: {product.name}\n\n"
                f"The new name is now active across the customer Store."
            )
            back_cb = f"admin:catmgr_prod:{product.id}:{slug}:{page}" if slug else "admin:catmgr"
            self._send_or_edit(
                chat_id, message_id, success_text,
                keyboard([
                    [('📦 View in Catalog', back_cb)],
                    [('◀️ Admin Menu', 'admin_menu')],
                ])
            )
        except Exception as exc:
            logger.error("rename_product_failed product_id=%s exc=%s", pid, exc, exc_info=True)
            self._send_or_edit(
                chat_id, message_id,
                f"⚠️ Failed to rename product: {exc}",
                keyboard([[('◀️ Catalog', 'admin:catmgr')]])
            )

    def _handle_catmgr_publish(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
        confirmed: bool = False,
    ) -> None:
        """Publish a product to the customer Store.

        Safety gates (ALL pre-mutation — no DB write before confirmation):
        - Product ownership is verified server-side before any action.
        - Any product that is a team_invite OR currently unavailable requires
          explicit admin confirmation (confirmed=True) before mutation.
        - CDK + available products publish directly without a confirmation screen.
        - set_product_visibility() is the ONLY mutation path — never direct.
        - AuditLog is written by the service layer on every successful publish.

        Confirmation matrix:
          CDK        + available   → publish directly
          CDK        + unavailable → unavailability confirmation screen
          team_invite + available   → team_invite confirmation screen
          team_invite + unavailable → combined confirmation screen (both warnings)
        """
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product not found or provider mismatch.\n\nThe catalog may have changed.",
                keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
            )
            return

        if product.store_visible:
            # Already published — idempotent, show detail
            self._render_catmgr_product_detail(chat_id, db, product_id, slug, page, message_id)
            return

        ptype        = self._catmgr_product_type(product)
        is_ti        = ptype == "team_invite"
        is_unavail   = not product.availability

        # ── Pre-mutation confirmation gates ──────────────────────────────────────
        if not confirmed and (is_ti or is_unavail):
            if is_ti and is_unavail:
                # Combined warning: both team_invite inputs AND supplier unavailability
                warn = (
                    f"⚠️ Publish Warning — {product.name}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"🔒 Buyer inputs required: This product requires buyer information "
                    f"(email / username / invite code) during checkout.\n\n"
                    f"⚠️ Supplier unavailable: The supplier currently reports this product "
                    f"as unavailable. Publishing it will NOT make it purchasable until "
                    f"supplier availability returns."
                )
            elif is_ti:
                # team_invite only
                warn = (
                    f"⚠️ Publish team_invite Product?\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"{product.name}\n\n"
                    f"🔒 This product requires buyer inputs (email / username / invite code) "
                    f"during checkout.\n\n"
                    f"Ensure the checkout flow has been tested before publishing."
                )
            else:
                # Unavailable only
                warn = (
                    f"⚠️ Publish Unavailable Product?\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"{product.name}\n\n"
                    f"The supplier currently reports this product as unavailable. "
                    f"Publishing it will make it visible in the Store but customers will "
                    f"NOT be able to complete checkout until supplier availability returns."
                )
            self._send_or_edit(
                chat_id, message_id, warn,
                keyboard([
                    [('✅ Publish Anyway', f'admin:catmgr_pub_confirm:{product.id}:{slug}:{page}')],
                    [('❌ Cancel', f'admin:catmgr:{slug}:{page}')],
                ])
            )
            return

        # ── All gates passed (confirmed=True or CDK+available) — execute mutation ─
        catalog = CatalogService(db, settings=self.settings)
        product, _ = catalog.set_product_visibility(product_id, visible=True, admin_telegram_id=admin_user_id)

        text = (
            f"👁 Product Published\n\n"
            f"{product.name}\n\n"
            f"The product is now visible in the customer Store."
        )
        self._send_or_edit(
            chat_id, message_id, text,
            keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
        )

    def _handle_catmgr_hide(
        self,
        chat_id: int,
        db,
        product_id: int,
        slug: str,
        page: int,
        admin_user_id: int,
        message_id: int | None = None,
    ) -> None:
        """Remove a product from the customer Store (set store_visible=False).

        Safety:
        - Product ownership verified server-side before any mutation.
        - Calls CatalogService.set_product_visibility — never directly mutates model.
        - Does NOT affect availability or provider configuration.
        """
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(
                chat_id, message_id,
                "⚠️ Product not found or provider mismatch.\n\nThe catalog may have changed.",
                keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
            )
            return

        if not product.store_visible:
            # Already hidden — idempotent
            self._render_catmgr_product_detail(chat_id, db, product_id, slug, page, message_id)
            return

        catalog = CatalogService(db, settings=self.settings)
        product, _ = catalog.set_product_visibility(product_id, visible=False, admin_telegram_id=admin_user_id)

        text = (
            f"🙈 Product Removed from Store\n\n"
            f"{product.name}\n\n"
            f"Customers will no longer see this product in the Store."
        )
        self._send_or_edit(
            chat_id, message_id, text,
            keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}'), ('◀️ Catalog', 'admin:catmgr')]])
        )

    # ---------------------------------------------------------------------------
    # End Phase 5B
    # ---------------------------------------------------------------------------

    def _show_admin_menu(self, chat_id: int, message_id: int | None = None, admin_uid: int | None = None) -> None:
        """Render the top-level admin control panel.

        Phase 5C: product-management actions moved inside Catalog -> Provider hierarchy.
        Includes direct '🖥 لوحة التحكم' login URL button for authorized admins.
        """
        text = (
            "🛠️ Admin Control Panel\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Select an action:"
        )
        db = self.db_factory()
        pending_count = 0
        try:
            from .services.catalog_approval_service import CatalogApprovalService
            pending_count = CatalogApprovalService(db).count_pending_changes()
        except Exception:
            pending_count = 0
        finally:
            db.close()

        dashboard_btn: dict[str, Any] | tuple[str, str] | None = None
        if admin_uid and self._is_admin(admin_uid):
            try:
                from .services.admin_auth import create_telegram_login_ticket
                db_ticket = self.db_factory()
                try:
                    _rec, _raw_ticket, _login_url = create_telegram_login_ticket(
                        db=db_ticket,
                        telegram_user_id=admin_uid,
                        settings=self.settings,
                    )
                    base_url = self.settings.admin_dashboard_url.rstrip("/")
                    web_app_url = f"{base_url}/telegram-auth?ticket={_raw_ticket}"
                    dashboard_btn = {"text": "🖥 لوحة التحكم", "web_app": {"url": web_app_url}}
                finally:
                    db_ticket.close()
            except Exception as e:
                logger.warning("Failed to generate dashboard login ticket for admin %s: %s", admin_uid, e)
                dashboard_btn = ("🖥 لوحة التحكم", "admin:dashboard_auth")

        approvals_label = f"🔔 Approvals ({pending_count})" if pending_count > 0 else "🔔 Approvals"
        buttons: list[list[Any]] = [[(approvals_label, 'admin:approvals:1')]]
        if dashboard_btn:
            buttons.append([dashboard_btn])
        buttons.extend([
            [('📊 Pricing Settings',   'admin_pricing')],
            [('📦 Catalog',            'admin:catmgr')],
            [('🏷️ Promotions',         'admin:promotions')],
            [('🎁 Giveaways',          'admin:giveaways')],
            [('🔔 Customer Alerts',    'admin:custnotify')],
            [('📢 Broadcast Message',  'admin:broadcast')],
            [('🛍️ Store',              'store')],
        ])
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _execute_broadcast(
        self, db, chat_id: int, admin_uid: int, text: str, message_id: int | None = None
    ) -> None:
        """Enqueue a message broadcast to all registered bot users.

        H3: The send loop runs in a background daemon thread (same pattern as
        _dispatch_giveaway_winner_broadcast) so the polling thread returns immediately.
        The admin receives an instant "Broadcast queued" confirmation with recipient count.
        A completion summary is delivered via a new Telegram message when the worker finishes.
        """
        if not text or not text.strip():
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Broadcast message cannot be empty.",
                keyboard([[("◀️ Admin Menu", "admin_menu")]])
            )
            return

        user_ids = list(
            db.scalars(
                select(User.telegram_user_id)
                .where(User.telegram_user_id.is_not(None))
                .distinct()
            )
        )
        total = len(user_ids)
        if total == 0:
            self._send_or_edit(
                chat_id,
                message_id,
                "ℹ️ No registered users found in the database to broadcast to.",
                keyboard([[("◀️ Admin Menu", "admin_menu")]])
            )
            return

        # Immediately acknowledge the request -- the polling thread must not block.
        self._send_or_edit(
            chat_id,
            message_id,
            (
                "📢 <b>Broadcast Queued</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"👥 <b>Recipients:</b> {total}\n\n"
                "The broadcast will be delivered in the background.\n"
                "<i>You will receive a completion summary when done.</i>"
            ),
            keyboard([]),
        )

        thread = threading.Thread(
            target=self._run_broadcast,
            args=(chat_id, admin_uid, text, user_ids),
            daemon=True,
            name=f"admin-broadcast-{admin_uid}",
        )
        thread.start()

    def _run_broadcast(
        self, chat_id: int, admin_uid: int, text: str, user_ids: list
    ) -> None:
        """Background worker: sends text to every user_id with rate-limiting and audit log.

        Adheres to Telegram's broadcast limits with ~25 msgs/sec pacing (0.04s sleep).
        Catches TelegramApiError per user so a single blocked user never aborts delivery.
        Opens its own DB session for the audit log (polling thread's session is not used).
        """
        total = len(user_ids)
        sent_count = 0
        fail_count = 0
        blocked_user_ids: list[int] = []

        for target_id in user_ids:
            try:
                self.client.send_message(target_id, text)
                sent_count += 1
            except TelegramApiError as exc:
                err_str = str(exc).lower()
                if "blocked" in err_str or "deactivated" in err_str:
                    blocked_user_ids.append(target_id)
                logger.warning(
                    "broadcast_delivery_failed target_id=%s exc=%s", target_id, exc
                )
                fail_count += 1
            except Exception as exc:
                logger.error(
                    "broadcast_unexpected_error target_id=%s exc=%s", target_id, exc, exc_info=True
                )
                fail_count += 1
            time.sleep(0.04)  # ~25 msgs/sec pacing

        db = self.db_factory()
        try:
            if blocked_user_ids:
                db.execute(
                    update(User)
                    .where(User.telegram_user_id.in_(blocked_user_ids))
                    .values(is_bot_blocked=True, blocked_at=utc_now())
                )
            log_entry = AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="ADMIN_BROADCAST",
                details={
                    "total": total,
                    "sent": sent_count,
                    "failed": fail_count,
                    "text_preview": text[:200],
                },
            )
            db.add(log_entry)
            db.commit()
        except Exception as exc:
            logger.error("broadcast_audit_log_failed exc=%s", exc, exc_info=True)
            db.rollback()
        finally:
            db.close()

        report_text = (
            "📢 <b>Broadcast Completed</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"👥 <b>Total Users:</b> {total}\n"
            f"✅ <b>Delivered:</b> {sent_count}\n"
            f"❌ <b>Blocked / Failed:</b> {fail_count}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Delivery process finished."
        )
        try:
            self.client.send_message(
                chat_id,
                report_text,
                reply_markup=keyboard([[("◀️ Admin Menu", "admin_menu")]])
            )
        except Exception as exc:
            logger.warning("broadcast_completion_report_failed chat_id=%s exc=%s", chat_id, exc)
    def _dispatch_giveaway_winner_broadcast(
        self, giveaway_id: int, winner_user_id: int, ticket_number: int
    ) -> None:
        """Asynchronously dispatch a mass DM broadcast announcing the giveaway winner."""
        thread = threading.Thread(
            target=self._run_giveaway_winner_broadcast,
            args=(giveaway_id, winner_user_id, ticket_number),
            daemon=True,
            name=f"gw-winner-broadcast-{giveaway_id}-{ticket_number}",
        )
        thread.start()

    def _run_giveaway_winner_broadcast(
        self, giveaway_id: int, winner_user_id: int, ticket_number: int
    ) -> None:
        """Worker thread executing the mass direct message broadcast to all users."""
        db = self.db_factory()
        try:
            gw = db.get(Giveaway, giveaway_id)
            winner_user = db.get(User, winner_user_id)
            if not gw or not winner_user:
                return

            if not getattr(gw, "auto_broadcast_winners", True):
                logger.info(
                    "giveaway_winner_broadcast_skipped gw=%s (auto_broadcast_winners disabled)",
                    giveaway_id,
                )
                return

            # Compute latest progress stats
            claimed_count = (
                db.scalar(
                    select(func.count(GiveawayWinner.id)).where(
                        GiveawayWinner.giveaway_id == giveaway_id
                    )
                )
                or 0
            )
            remaining_prizes = max(0, gw.winner_count - claimed_count)
            is_ended = (remaining_prizes == 0) or (gw.status == "ENDED")

            # Determine winner display name
            first = (winner_user.first_name or "").strip()
            last = (winner_user.last_name or "").strip()
            full = f"{first} {last}".strip()
            username = winner_user.username
            if username:
                winner_name_safe = html.escape(f"{full} (@{username})" if full else f"@{username}")
            elif full:
                winner_name_safe = html.escape(full)
            else:
                winner_name_safe = "Lucky Participant"

            # Determine prize display name
            if gw.product:
                prize_display = gw.product.custom_name or gw.product.name
            elif gw.winner_message:
                prize_display = gw.name
            else:
                prize_display = "Exclusive Prize"
            prize_name_safe = html.escape(prize_display)
            gw_name_safe = html.escape(gw.name)

            if is_ended:
                status_text = "🏁 <b>COMPLETED</b>"
                remaining_text = "0 prizes left (All claimed!)"
                cta_text = "👏 <i>Congratulations to all winners! Stay tuned for the next giveaway!</i>"
                buttons = [[("🛍️ Visit Store", "store")]]
            else:
                status_text = "🟢 <b>ACTIVE</b>"
                remaining_text = f"<b>{remaining_prizes}</b> prize{'s' if remaining_prizes != 1 else ''} still up for grabs! 🎟"
                cta_text = "💡 <i>Choose your lucky number now before all tickets are claimed!</i>"
                buttons = [[("🎁 Enter Giveaway", f"giveaway:{gw.id}")]]

            broadcast_text = (
                "🎉 🏆 <b>GIVEAWAY WINNER ANNOUNCEMENT!</b> 🏆 🎉\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 <b>Winner:</b> {winner_name_safe}\n"
                f"🎟 <b>Winning Ticket:</b> #{ticket_number:02d}\n"
                f"🎁 <b>Prize:</b> {prize_name_safe}\n\n"
                "📊 <b>Campaign Progress & Status:</b>\n"
                f"• <b>Campaign:</b> {gw_name_safe}\n"
                f"• <b>Prizes Claimed:</b> {claimed_count} / {gw.winner_count}\n"
                f"• <b>Remaining:</b> {remaining_text}\n"
                f"• <b>Status:</b> {status_text}\n\n"
                f"{cta_text}"
            )
            markup = keyboard(buttons)

            # Query all registered telegram user IDs
            user_ids = list(
                db.scalars(
                    select(User.telegram_user_id)
                    .where(User.telegram_user_id.is_not(None))
                    .distinct()
                )
            )
            total = len(user_ids)
            sent_count = 0
            fail_count = 0

            for target_id in user_ids:
                try:
                    self.client.send_message(target_id, broadcast_text, reply_markup=markup)
                    sent_count += 1
                except TelegramApiError as exc:
                    logger.debug("gw_broadcast_delivery_failed target_id=%s exc=%s", target_id, exc)
                    fail_count += 1
                except Exception as exc:
                    logger.debug("gw_broadcast_unexpected_error target_id=%s exc=%s", target_id, exc)
                    fail_count += 1
                time.sleep(0.04)  # ~25 msgs/sec pacing

            try:
                log_entry = AuditLog(
                    actor_type="system",
                    actor_id=str(winner_user_id),
                    event_type="GIVEAWAY_WINNER_BROADCAST",
                    details={
                        "giveaway_id": giveaway_id,
                        "ticket_number": ticket_number,
                        "total": total,
                        "sent": sent_count,
                        "failed": fail_count,
                    },
                )
                db.add(log_entry)
                db.commit()
            except Exception as exc:
                logger.error("gw_broadcast_audit_log_failed exc=%s", exc, exc_info=True)
                db.rollback()
        except Exception as exc:
            logger.error("run_giveaway_winner_broadcast_failed gw_id=%s exc=%s", giveaway_id, exc, exc_info=True)
        finally:
            db.close()

    def _render_pricing_settings(self, chat_id: int, db, message_id: int | None = None) -> None:
        ps = PricingSettingsService(db)
        info = ps.describe(self.settings)
        source_label = "💾 DB" if info["source"] == "database" else "📦 .env defaults"
        last_updated = info["last_updated_at"].strftime("%Y-%m-%d %H:%M UTC") if info["last_updated_at"] else "never"
        markup_label = f"{info['markup_value']}% ({info['markup_type']})"

        fx_mode = info.get("rate_mode", "MANUAL")
        manual_fx = f"{info['manual_usd_to_egp_rate']} EGP" if info.get("manual_usd_to_egp_rate") else "Not set"
        live_fx = f"{info['live_usd_to_egp_rate']} EGP" if info.get("live_usd_to_egp_rate") else "Not set"
        spread = f"{info['admin_spread_egp']} EGP"
        eff_fx = f"{info['effective_fx_rate']} EGP/USD" if info.get("effective_fx_rate") else "⚠️ Unavailable"
        live_time = info["live_rate_updated_at"].strftime("%Y-%m-%d %H:%M UTC") if info.get("live_rate_updated_at") else "never"
        crypto_status = "✅ Ready" if (self.settings.cryptobot_is_configured() and info.get("fx_available")) else "⚠️ Inactive/Missing token or rate"

        text = (
            f"📊 Global Pricing Settings [{source_label}]\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Default Markup:        {markup_label}\n"
            f"Minimum Profit:        {info['min_profit_egp']} EGP\n"
            f"Est. Gateway Fee:      {info['estimated_gateway_fee_percent']}% (ESTIMATED)\n"
            f"Risk Reserve:          {info['risk_reserve_egp']} EGP\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💵 <b>USD/EGP Exchange Rate Engine</b>\n"
            f"Active FX Mode:        <b>{fx_mode}</b>\n"
            f"Manual Rate:           {manual_fx}\n"
            f"Live Provider Rate:    {live_fx} (updated {live_time})\n"
            f"Admin Spread:          {spread}\n"
            f"Effective Rate:        <b>{eff_fx}</b>\n"
            f"CryptoBot Gateway:     {crypto_status}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Last updated: {last_updated}\n"
            f"Updated by: {info['last_updated_by']}\n\n"
            f"💡 Tap a button below to edit any parameter:"
        )
        buttons = [
            [('📈 Edit Markup %', 'admin:pricing:markup'), ('💵 Edit Min Profit', 'admin:pricing:min_profit')],
            [('💳 Edit Gateway Fee', 'admin:pricing:fee'), ('🛡️ Edit Risk Reserve', 'admin:pricing:reserve')],
            [('📌 Set Manual FX Rate', 'admin:pricing:manual_fx'), ('🔄 Refresh Live FX', 'admin:pricing:refresh_fx')],
            [('⚙️ Switch FX Mode', 'admin:pricing:toggle_mode'), ('📊 Set Admin Spread', 'admin:pricing:spread')],
            [('◀️ Admin Menu', 'admin_menu')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _render_admin_promotions(self, chat_id: int, db, message_id: int | None = None) -> None:
        service = PromotionsService(db)
        is_custom = service.is_customized()
        status_label = "Customized" if is_custom else "Default"
        current_text = service.get_text()

        display_text = (
            "🏷️ Promotions Manager\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Status: {status_label}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Active Promotions Content:\n"
            "────────────────────\n"
            f"{current_text}\n"
            "────────────────────"
        )
        buttons = [
            [('✏️ Edit Text', 'admin:promotions:edit')],
        ]
        if is_custom:
            buttons.append([('🔄 Reset to Default', 'admin:promotions:reset')])
        buttons.append([('◀️ Admin Menu', 'admin_menu')])
        self._send_or_edit(chat_id, message_id, display_text, keyboard(buttons))

    def _render_customer_notifications_menu(
        self, chat_id: int, db, message_id: int | None = None
    ) -> None:
        from .services.customer_notifications import CustomerNotificationSettingsService
        svc = CustomerNotificationSettingsService(db)
        settings = svc.get_settings()
        status_text = "🟢 Enabled" if settings.new_customer_enabled else "🔴 Disabled"
        topic_info = f"#{settings.topic_name} (ID: {settings.topic_thread_id})" if settings.topic_thread_id else f"{settings.topic_name} (Not synced yet)"

        text = (
            "🔔 <b>New Customer Notifications</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>Status:</b> {status_text}\n"
            f"<b>Target Topic:</b> {topic_info}\n\n"
            "When enabled, a notification is posted to the forum topic whenever a new customer registers on the bot or web app."
        )

        toggle_btn = (
            ("🔴 Turn OFF Notifications", "admin:custnotify:toggle")
            if settings.new_customer_enabled
            else ("🟢 Turn ON Notifications", "admin:custnotify:toggle")
        )

        buttons = [
            [toggle_btn],
            [("🔄 Sync / Re-create Topic", "admin:custnotify:synctopic")],
            [("◀️ Admin Menu", "admin_menu")],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _toggle_customer_notifications(
        self, chat_id: int, db, admin_uid: int, message_id: int | None = None
    ) -> None:
        from .services.customer_notifications import CustomerNotificationSettingsService
        svc = CustomerNotificationSettingsService(db)
        settings = svc.get_settings()
        new_val = not settings.new_customer_enabled
        svc.update_settings(new_customer_enabled=new_val, updated_by=f"admin_{admin_uid}")
        self._render_customer_notifications_menu(chat_id, db, message_id)

    def _sync_customer_notifications_topic(
        self, chat_id: int, db, admin_uid: int, message_id: int | None = None
    ) -> None:
        from .services.customer_notifications import CustomerNotificationSettingsService
        from .support_bot import SupportTelegramClient
        group_chat_id = self.settings.effective_support_group_chat_id()
        if not group_chat_id:
            self.client.send_message(chat_id, "⚠️ No support group chat configured in settings.")
            return

        token = self.settings.support_bot_token or self.settings.telegram_bot_token
        if not token:
            self.client.send_message(chat_id, "⚠️ Telegram bot token not configured.")
            return

        support_client = SupportTelegramClient(token)
        svc = CustomerNotificationSettingsService(db)
        svc.sync_or_create_topic(support_client, group_chat_id, updated_by=f"admin_{admin_uid}")
        self._render_customer_notifications_menu(chat_id, db, message_id)

    def _handle_text(self, db, chat_id: int, user: dict, text: str) -> None:
        uid = user["id"]

        # -----------------------------------------------------------------------
        # Priority 1: Admin pending input (pricing settings, broadcast, promotions, price change)
        # When an admin is actively in an admin input prompt, admin commands take
        # absolute priority over dangling customer checkout sessions.
        # -----------------------------------------------------------------------
        if self._is_admin(uid) and uid in self._admin_states:
            state = self._admin_states[uid]
            # State expires after ADMIN_STATE_TTL_SECONDS (5 minutes).
            # created_at may be missing or None (malformed state); treat both as expired (0.0).
            _created_at = state.get("created_at") or 0.0
            if time.time() - _created_at > ADMIN_STATE_TTL_SECONDS:
                self._admin_states.pop(uid, None)
                self._show_store(chat_id, db)
                return

            # An active admin prompt takes precedence: abandon any lingering checkout session
            self._abandon_active_checkout_session(db, uid)

            action = state.get("action")

            if action == "awaiting_markup_input":
                try:
                    raw_val = text.strip().rstrip("%").strip()
                    val = Decimal(raw_val)
                    PricingSettingsService(db).update(uid, markup_percent=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ Default markup set to {val}%\n\nFuture catalog sync will use this markup."
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid percentage (e.g. 20 or 25.5):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_min_profit_input":
                try:
                    val = Decimal(text.strip())
                    PricingSettingsService(db).update(uid, min_profit_egp=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ Minimum profit set to {val} EGP\n\nProducts priced below this profit will be blocked from checkout."
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid number in EGP (e.g. 50):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_gateway_fee_input":
                try:
                    raw_val = text.strip().rstrip("%").strip()
                    val = Decimal(raw_val)
                    PricingSettingsService(db).update(uid, gateway_fee_percent=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ ESTIMATED gateway fee set to {val}%\n\n⚠️ This is an operational ESTIMATE. The Sha7nawy API does not publish an official fee rate."
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid percentage (e.g. 3.0 or 2.5):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_risk_reserve_input":
                try:
                    val = Decimal(text.strip())
                    PricingSettingsService(db).update(uid, risk_reserve_egp=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ Risk reserve buffer set to {val} EGP"
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid number in EGP (e.g. 10):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_manual_fx_input":
                try:
                    clean_val = text.strip().replace(",", ".")
                    val = Decimal(clean_val)
                    if val <= Decimal("0") or not val.is_finite():
                        raise ValueError("Exchange rate must be positive and finite")
                    PricingSettingsService(db).update(uid, manual_usd_to_egp_rate=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ Manual USD/EGP exchange rate pinned to <b>{val:.2f} EGP</b>"
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid positive number in EGP (e.g. 50.00):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_spread_input":
                try:
                    clean_val = text.strip().replace(",", ".")
                    val = Decimal(clean_val)
                    if not val.is_finite():
                        raise ValueError("Spread must be finite")
                    PricingSettingsService(db).update(uid, admin_spread_egp=val, settings=self.settings)
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        f"✅ Admin spread for AUTO_LIVE mode set to <b>{val:+.2f} EGP</b>"
                    )
                    self._render_pricing_settings(chat_id, db)
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid number in EGP (e.g. 1.50 or 0.00):",
                        keyboard([[('◀️ Cancel', 'admin_pricing')]])
                    )
                return

            if action == "awaiting_broadcast_text":
                broadcast_text = text.strip()
                if not broadcast_text:
                    self.client.send_message(
                        chat_id,
                        "⚠️ Broadcast message cannot be empty. Please send your announcement message:",
                        keyboard([[('◀️ Cancel', 'admin_menu')]])
                    )
                    return

                self._admin_states[uid] = {
                    "action": "broadcast_confirm",
                    "text": broadcast_text,
                    "created_at": time.time(),
                }
                user_count = db.scalar(
                    select(func.count(User.id)).where(User.telegram_user_id.is_not(None))
                ) or 0
                preview_text = (
                    "📢 <b>Broadcast Preview</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"👥 <b>Target Audience:</b> {user_count} registered users\n\n"
                    "📝 <b>Message Preview:</b>\n"
                    "────────────────────\n"
                    f"{broadcast_text}\n"
                    "────────────────────\n\n"
                    "⚠️ <i>Are you sure you want to send this broadcast to all users?</i>"
                )
                self.client.send_message(
                    chat_id,
                    preview_text,
                    keyboard([
                        [('✅ Confirm & Send', 'admin:broadcast:confirm'), ('❌ Cancel', 'admin_menu')]
                    ])
                )
                return

            if action == "awaiting_promotions_text":
                promotions_text = text.strip()
                if not promotions_text:
                    self.client.send_message(
                        chat_id,
                        "⚠️ Promotions text cannot be empty.\n\nPlease send the new promotions message:",
                        keyboard([[('◀️ Cancel', 'admin:promotions')]])
                    )
                    return
                if len(promotions_text) > 3500:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Promotions text is too long ({len(promotions_text)} characters, maximum 3500).\n\nPlease send a shorter promotions message:",
                        keyboard([[('◀️ Cancel', 'admin:promotions')]])
                    )
                    return

                self._admin_states[uid] = {
                    "action": "confirm_promotions_text",
                    "text": promotions_text,
                    "created_at": time.time(),
                }
                preview_text = (
                    "🏷️ <b>Promotions Preview</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "Please review your changes before applying:\n\n"
                    "<b>Proposed Content:</b>\n"
                    "────────────────────\n"
                    f"{promotions_text}\n"
                    "────────────────────\n\n"
                    "⚠️ <i>Apply this new text to the customer Promotions section?</i>"
                )
                self.client.send_message(
                    chat_id,
                    preview_text,
                    keyboard([
                        [('✅ Confirm & Save', 'admin:promotions:confirm'), ('❌ Cancel', 'admin:promotions')]
                    ])
                )
                return

            if action == "awaiting_product_name_input":
                new_name_raw = text.strip()
                pid = state.get("product_id")
                slug = state.get("slug", "")
                page = state.get("page", 1)
                cancel_cb = f"admin:catmgr_prod:{pid}:{slug}:{page}" if slug else "admin:catmgr"

                if not new_name_raw:
                    self.client.send_message(
                        chat_id,
                        "⚠️ Product name cannot be empty or whitespace-only.\n\nPlease send the new product name:",
                        keyboard([[('◀️ Cancel', cancel_cb)]])
                    )
                    return

                if len(new_name_raw) > 255:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Product name is too long ({len(new_name_raw)} characters, maximum 255).\n\nPlease send a shorter product name:",
                        keyboard([[('◀️ Cancel', cancel_cb)]])
                    )
                    return

                product = db.get(Product, pid)
                if product is None:
                    self._admin_states.pop(uid, None)
                    self.client.send_message(
                        chat_id,
                        "⚠️ Product not found. The catalog may have changed.",
                        keyboard([[('◀️ Catalog', 'admin:catmgr')]])
                    )
                    return

                state["action"] = "confirm_product_rename"
                state["proposed_name"] = new_name_raw
                state["created_at"] = time.time()

                preview_text = (
                    "⚠️ <b>Confirm Product Rename</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Product ID:    {product.id}\n"
                    f"Current Name:  <b>{product.display_name}</b>\n"
                    f"Original Name: {product.name}\n"
                    f"New Name:      <b>{new_name_raw}</b>\n\n"
                    "<i>Are you sure you want to rename this product?</i>"
                )
                self.client.send_message(
                    chat_id,
                    preview_text,
                    keyboard([
                        [('✅ Confirm', 'admin:catmgr_nameconf'), ('❌ Cancel', cancel_cb)]
                    ])
                )
                return

            if state.get("action") == "awaiting_price_input":
                slug = state.get("slug")
                pid = state.get("product_id")
                page = state.get("page", 1)
                from_prod_detail = state.get("from_prod_detail", False)

                cancel_cb = (
                    f"admin:catmgr_prod:{pid}:{slug}:{page}"
                    if (from_prod_detail and pid and slug)
                    else (f"admin:catmgr_price_cancel:{slug}" if slug else "admin:price_cancel")
                )
                try:
                    new_price = validate_admin_price_input(text)
                except ValueError as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ {exc}\n\nPlease send a valid price number (e.g. 800 or 799.50):",
                        keyboard([[('❌ Cancel', cancel_cb)]])
                    )
                    return

                state["action"] = "confirm_price_change"
                state["new_price"] = new_price

                cost_usdt = state.get("cost_usdt")
                cost_line = f"Original price:\n{cost_usdt} USDT\n\n" if cost_usdt is not None else ""

                confirm_text = (
                    f"⚠️ <b>Confirm Price Change</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Product:\n"
                    f"<b>{state['product_name']}</b>\n\n"
                    f"Old Price:\n"
                    f"<b>{state['current_price']} {state['currency']}</b>\n\n"
                    f"{cost_line}"
                    f"New Price:\n"
                    f"<b>{new_price} {state['currency']}</b>\n\n"
                    f"<i>Are you sure you want to update this price?</i>"
                )
                confirm_cb = (
                    f"admin:catmgr_priceconf:{pid}:{slug}:{page}"
                    if (pid and slug)
                    else (f"admin:catmgr_priceconf:{state['product_id']}:{slug}" if slug else f"admin:price_confirm:{state['product_id']}")
                )
                self.client.send_message(
                    chat_id,
                    confirm_text,
                    keyboard([
                        [('✅ Confirm', confirm_cb), ('❌ Cancel', cancel_cb)]
                    ])
                )
                return

            if action == "gw_create_name":
                gw_name = text.strip()
                if not gw_name:
                    self.client.send_message(
                        chat_id,
                        "⚠️ Giveaway name cannot be empty.\n\nPlease send the campaign title:",
                        keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                    )
                    return
                if len(gw_name) > 100:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Giveaway name is too long ({len(gw_name)} characters, maximum 100).\n\nPlease send a shorter title:",
                        keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                    )
                    return
                state["name"] = gw_name
                state["action"] = "gw_create_desc"
                self.client.send_message(
                    chat_id,
                    f"🎁 <b>Create Giveaway — Step 2/5: Description (Optional)</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Campaign Title: <b>{gw_name}</b>\n\n"
                    "Please send a brief description to show customers, or tap Skip:",
                    keyboard([
                        [('⏩ Skip Description', 'admin:gw:skip_desc')],
                        [('◀️ Cancel', 'admin:giveaways')],
                    ])
                )
                return

            if action == "gw_create_desc":
                gw_desc = text.strip()
                if len(gw_desc) > 1000:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Description is too long ({len(gw_desc)} characters, maximum 1000).\n\nPlease send a shorter description:",
                        keyboard([
                            [('⏩ Skip Description', 'admin:gw:skip_desc')],
                            [('◀️ Cancel', 'admin:giveaways')],
                        ])
                    )
                    return
                state["description"] = gw_desc
                state["action"] = "gw_create_tickets"
                self.client.send_message(
                    chat_id,
                    "🎟 <b>Create Giveaway — Step 3/5: Total Tickets</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "How many total ticket numbers should this giveaway have?\n\n"
                    "💡 <i>Enter a number between 5 and 50 (e.g. 20):</i>",
                    keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                )
                return

            if action == "gw_create_tickets":
                try:
                    ticket_count = int(text.strip())
                    if not (5 <= ticket_count <= 50):
                        raise ValueError("Ticket count must be between 5 and 50.")
                except ValueError:
                    self.client.send_message(
                        chat_id,
                        "❌ Ticket count must be between 5 and 50.\n\nPlease enter a valid number (5-50):",
                        keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                    )
                    return
                state["ticket_count"] = ticket_count
                state["action"] = "gw_create_winners"
                max_w = min(ticket_count, 20)
                self.client.send_message(
                    chat_id,
                    f"🏆 <b>Create Giveaway — Step 4/5: Number of Winners</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Total Tickets: <b>{ticket_count}</b>\n\n"
                    f"How many winning tickets should be hidden among the {ticket_count} tickets?\n\n"
                    f"💡 <i>Enter a number between 1 and {max_w} (e.g. {min(5, max_w)}):</i>",
                    keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                )
                return

            if action == "gw_create_winners":
                ticket_count = state.get("ticket_count", 20)
                max_w = min(ticket_count, 20)
                try:
                    winner_count = int(text.strip())
                    if winner_count > ticket_count:
                        raise ValueError("Winner count cannot exceed the number of tickets.")
                    if not (1 <= winner_count <= max_w):
                        raise ValueError(f"Winner count must be between 1 and {max_w}.")
                except ValueError as exc:
                    self.client.send_message(
                        chat_id,
                        f"❌ {exc}\n\nPlease enter a valid number (1-{max_w}):",
                        keyboard([[('◀️ Cancel', 'admin:giveaways')]])
                    )
                    return
                state["winner_count"] = winner_count
                state["action"] = "gw_create_duration"
                self.client.send_message(
                    chat_id,
                    f"📅 <b>Create Giveaway — Step 5/5: Schedule & Duration</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Tickets: <b>{ticket_count}</b> | Winners: <b>{winner_count}</b>\n\n"
                    "Choose how this giveaway should run:",
                    keyboard([
                        [('🟢 Start Now (24 Hours)', 'admin:gw:dur:24'), ('🟢 Start Now (3 Days)', 'admin:gw:dur:72')],
                        [('🟢 Start Now (7 Days)', 'admin:gw:dur:168'), ('🟢 Start Now (No Expiry)', 'admin:gw:dur:0')],
                        [('⏰ Schedule for Later (In 24h, Runs 3 Days)', 'admin:gw:sched:24:72')],
                        [('◀️ Cancel', 'admin:giveaways')],
                    ])
                )
                return

        # -----------------------------------------------------------------------
        # Priority 1.5: Customer pending promo code direct redemption
        # -----------------------------------------------------------------------
        if uid in self._user_states:
            st = self._user_states[uid]
            if time.time() - st.get("created_at", 0) <= 300:
                action = st.get("action")
                if action == "awaiting_promo_redeem":
                    self._user_states.pop(uid, None)
                    self._handle_promocode_redemption(db, chat_id, user, text)
                    return
                elif action == "awaiting_deposit_amount":
                    self._handle_deposit_amount_text(db, chat_id, user, text)
                    return
                elif action == "awaiting_deposit_wallet_number":
                    self._handle_deposit_phone_text(db, chat_id, user, text, st)
                    return
            else:
                self._user_states.pop(uid, None)

        # -----------------------------------------------------------------------
        # Priority 2: Active input collection
        # A CheckoutSession is ACTIVE and has pending_input_field set, meaning the
        # customer is partway through sequential field collection for a team_invite
        # product.
        # -----------------------------------------------------------------------
        session = db.scalar(
            select(CheckoutSession)
            .where(CheckoutSession.telegram_user_id == uid, CheckoutSession.state == "ACTIVE")
            .order_by(CheckoutSession.created_at.desc())
        )
        if session and session.pending_input_field and not session.wallet_method:
            if session.pending_input_field == "promocode":
                self._handle_promocode_input(db, chat_id, session, text)
                return
            self._handle_input_field_text(db, chat_id, session, text)
            return

        # -----------------------------------------------------------------------
        # Priority 3: Active input correction
        # The customer has an order in FULFILLMENT_REVIEW with awaiting_input_correction=True.
        # Their free text is the corrected buyer input.
        # -----------------------------------------------------------------------
        correcting_order = db.scalar(
            select(Order)
            .where(
                Order.user.has(telegram_user_id=uid),
                Order.awaiting_input_correction.is_(True),
                Order.status == OrderStatus.FULFILLMENT_REVIEW.value,
            )
            .order_by(Order.created_at.desc())
            .limit(1)
        )
        if correcting_order is not None:
            self._handle_correction_text(db, chat_id, correcting_order, text)
            return

        # -----------------------------------------------------------------------
        # Priority 4: Active checkout session (wallet number entry)
        # The customer has chosen a wallet and must now send their phone number.
        # -----------------------------------------------------------------------
        if session and session.wallet_method:
            clean_digits = "".join(ch for ch in text.strip() if ch.isdigit())
            if len(clean_digits) != 11 or not clean_digits.startswith("01"):
                self.client.send_message(
                    chat_id,
                    "⚠️ Invalid wallet number.\n\nPlease send your 11-digit Egyptian mobile wallet number (e.g. 01012345678):",
                    keyboard([[('◀️ Cancel & Back to Store', 'store')]])
                )
                return
            service = OrderService(db, self.settings)
            try:
                service.set_checkout_payment_details(session.id, session.wallet_method)
                order = service.create_order_from_checkout(session.id, clean_digits)
                order, payment, message = service.create_payment_request(
                    order.id, clean_digits, Sha7nawyPaymentProvider(self.settings)
                )
            except (CheckoutError, ProviderError) as exc:
                self.client.send_message(
                    chat_id,
                    f"⚠️ {exc}",
                    keyboard([[('🛍️ Store Menu', 'store')]])
                )
                return
            wallet_name = {
                "vf_cash": "Vodafone Cash",
                "or_cash": "Orange Cash",
                "et_cash": "Etisalat Cash",
            }.get(payment.wallet_method, payment.wallet_method)
            # team_invite products deliver asynchronously — show appropriate message.
            meta = (order.product.product_metadata or {}) if order.product else {}
            supplier_raw = meta.get("supplier_raw") or {}
            is_team_invite = str(supplier_raw.get("reseller_product_type") or "").lower() == "team_invite"
            delivery_note = (
                "⏳ Your product is being prepared. We will notify you as soon as your invite is ready."
                if is_team_invite
                else "⚡ After you approve the wallet request on your phone, Subzone will verify the transaction and deliver your product immediately."
            )
            discount_line = (
                f"Discount:    -{order.discount_amount} {order.currency}\n"
                if order.discount_amount and order.discount_amount > Decimal("0.00")
                else ""
            )
            self.client.send_message(
                chat_id,
                f"💳 Payment Request Created\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"Order ID:    {order.internal_order_id}\n"
                f"Quantity:    {order.quantity}\n"
                f"Unit price:  {order.customer_price} {order.currency}\n"
                f"{discount_line}"
                f"Total:       {payment.amount} {payment.currency}\n"
                f"Wallet:      {wallet_name}\n"
                f"Phone:       {clean_digits}\n"
                f"Reference:   {payment.gateway_reference or 'N/A'}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"{message}\n\n"
                f"{delivery_note}",
                keyboard([
                    [('📦 View Order Status', f'order:{order.id}')],
                    [('❌ Cancel Payment', f'cancel_pay:{order.id}')],
                    [('🛍️ Store Menu', 'store')]
                ])
            )
            return

        # -----------------------------------------------------------------------
        # Priority 5: Default fallback
        # -----------------------------------------------------------------------
        self._show_store(chat_id, db)

    # ---------------------------------------------------------------------------
    # Phase 4: team_invite input collection helpers
    # ---------------------------------------------------------------------------

    def _abandon_active_checkout_session(self, db, telegram_user_id: int) -> None:
        """Abandon any ACTIVE CheckoutSession for this user.

        Called by navigation commands, cancel buttons, and callbacks so that
        mid-checkout state is never left dangling. Safe to call when no session exists.
        Sensitive: clears collected_inputs to minimise retention.
        """
        sessions = list(db.scalars(
            select(CheckoutSession).where(
                CheckoutSession.telegram_user_id == telegram_user_id,
                CheckoutSession.state == "ACTIVE",
            )
        ))
        for s in sessions:
            s.state = "ABANDONED"
            s.collected_inputs = {}
            s.pending_input_field = None
            s.wallet_method = None
        if sessions:
            db.commit()

    def _abandon_active_input_session(self, db, telegram_user_id: int) -> None:
        """Backward compatibility alias for _abandon_active_checkout_session."""
        self._abandon_active_checkout_session(db, telegram_user_id)

    def _get_input_collector(self, db, session: CheckoutSession) -> InputCollectorService | None:
        """Return an InputCollectorService for the session's product, or None on error."""
        product = db.get(Product, session.product_id)
        if product is None:
            return None
        return InputCollectorService(product.product_metadata)

    def _send_field_prompt(self, chat_id: int, session: CheckoutSession, field, product_name: str) -> None:
        """Send the prompt for a single input field and persist pending_input_field."""
        session.pending_input_field = field.name
        prompt = InputCollectorService.prompt_for_field(field, product_name)
        self.client.send_message(
            chat_id,
            prompt,
            keyboard([[('❌ Cancel', f'input_cancel:{session.id}')]])
        )

    def _handle_input_field_text(self, db, chat_id: int, session: CheckoutSession, text: str) -> None:
        """Process customer free-text during active field collection.

        Validates the submitted value. On success, stores it and advances to
        the next field or shows the confirmation screen.
        Security: raw text is NEVER logged.
        """
        collector = self._get_input_collector(db, session)
        if collector is None:
            self.client.send_message(chat_id, "⚠️ Product not found. Please start again.",
                                     keyboard([[('🛍️ Store Menu', 'store')]]))
            return

        required = collector.get_required_fields()
        field = next((f for f in required if f.name == session.pending_input_field), None)
        if field is None:
            # Stale state — clear and re-prompt
            session.pending_input_field = None
            db.commit()
            self.client.send_message(chat_id, "⚠️ Something went wrong. Please start again.",
                                     keyboard([[('🛍️ Store Menu', 'store')]]))
            return

        result = collector.validate(field, text)
        if not result.ok:
            # Re-prompt. Security: error_message describes FORMAT, never echoes the value.
            self.client.send_message(
                chat_id,
                result.error_message or "⚠️ Invalid input. Please try again:",
                keyboard([[('❌ Cancel', f'input_cancel:{session.id}')]])
            )
            return

        # Store validated value in session (sensitive — never logged)
        current = dict(session.collected_inputs or {})
        current[field.name] = result.normalized_value
        session.collected_inputs = current

        # Find next field
        progress = collector.resume_progress(current, None)
        next_field = progress.next_field

        if next_field:
            session.pending_input_field = next_field.name
            db.commit()
            product = db.get(Product, session.product_id)
            self._send_field_prompt(chat_id, session, next_field, product.display_name if product else "your product")
        else:
            # All fields collected — show confirmation screen
            session.pending_input_field = None
            db.commit()
            product = db.get(Product, session.product_id)
            product_name = product.display_name if product else "your product"
            confirm_text = InputCollectorService.confirmation_text(current, product_name)
            self.client.send_message(
                chat_id,
                confirm_text,
                keyboard([
                    [('✅ Yes, Continue', f'input_confirm:{session.id}'),
                     ('✏️ Re-enter', f'input_reenter:{session.id}')],
                    [('❌ Cancel', f'input_cancel:{session.id}')]
                ])
            )

    def _handle_promocode_input(self, db, chat_id: int, session: CheckoutSession, text: str) -> None:
        """Process customer promo code text submission."""
        code = text.strip()
        promosvc = PromoCodeService(db, self.settings)
        ok, msg, discount, _ = promosvc.apply_to_checkout_session(session.id, code, session.telegram_user_id)
        if ok:
            session.pending_input_field = None
            db.commit()
            self.client.send_message(
                chat_id,
                f"🎉 <b>Promo code applied!</b>\nYou saved <b>{discount} EGP</b> on this order.",
            )
            self._choose_wallet(chat_id, session.id, db=db)
        else:
            self.client.send_message(
                chat_id,
                f"⚠️ <b>Promo Code Error</b>\n{html.escape(msg)}\n\nPlease try another code or cancel:",
                keyboard([
                    [('◀️ Back to Checkout', f'promo_cancel:{session.id}')]
                ]),
            )

    def _prompt_promocode_redemption(self, chat_id: int, user: dict, message_id: int | None = None) -> None:
        """Prompt user to enter their promo code for giveaway tickets or rewards."""
        uid = user["id"]
        self._user_states[uid] = {"action": "awaiting_promo_redeem", "created_at": time.time()}
        text = (
            "🎟 <b>Redeem Promo Code</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Please send your promo code below to claim your reward (giveaway tickets, free products, or special gifts):\n\n"
            "<i>Or send /cancel to return to Giveaways.</i>"
        )
        buttons = [[('◀️ Back to Giveaways', 'giveaways')]]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_promocode_redemption(self, db: Any, chat_id: int, user: dict, raw_code: str) -> None:
        """Process direct promo code redemption without requiring a checkout order."""
        uid = user["id"]
        self._user_states.pop(uid, None)
        code = raw_code.strip()
        if not code:
            self.client.send_message(
                chat_id,
                "⚠️ Promo code cannot be empty.\n\nPlease send a valid promo code:",
                keyboard([[('◀️ Back to Giveaways', 'giveaways')]])
            )
            return

        # Per-user cooldown guard for giveaway-chance promo codes (anti-spam).
        # We check BEFORE calling the service so we don't waste a DB round-trip.
        # Atomic test-and-set: prevents race conditions between concurrent requests.
        if not self._giveaway_promo_cooldowns.acquire(uid):
            remaining = self._giveaway_promo_cooldowns.get_remaining(uid)
            self.client.send_message(
                chat_id,
                f"⏱ <b>Please wait before redeeming another giveaway ticket code.</b>\n\n"
                f"You can redeem your next code in <b>{remaining} second{'s' if remaining != 1 else ''}</b>.",
                keyboard([[('🎁 Back to Giveaways', 'giveaways')]])
            )
            return

        db_user = db.scalar(select(User).where(User.telegram_user_id == uid))
        if db_user is None:
            orders = OrderService(db, self.settings)
            db_user = orders.upsert_user(
                uid, user.get("username"), user.get("first_name"), user.get("last_name"), user.get("language_code")
            )

        promosvc = PromoCodeService(db, self.settings)
        ok, msg, details = promosvc.redeem_promo_code(code, db_user.id)

        if ok:
            rew_type = details.get("reward_type")
            rew_msg = details.get("reward_message")
            rew_msg_block = ""
            if rew_msg:
                rew_msg_block = f"\n\n💬 <b>Message:</b>\n{html.escape(rew_msg)}"

            if rew_type == "PRODUCT":
                self._giveaway_promo_cooldowns.release(uid)
                prod_name = html.escape(details.get("product_name") or "Product")
                order_internal_id = html.escape(details.get("internal_order_id") or "")
                text = (
                    "🎉 <b>Promo Code Redeemed!</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"📦 <b>Reward:</b> Free Product — <b>{prod_name}</b>\n"
                    f"🧾 <b>Order ID:</b> <code>{order_internal_id}</code>\n"
                    "📊 <b>Status:</b> Order confirmed & queued for automated fulfillment!"
                    f"{rew_msg_block}\n\n"
                    "<i>You can track your order delivery anytime in /orders!</i>"
                )
                buttons: list[list[Any]] = [
                    [('📦 View My Orders', 'orders')],
                    [('🛍️ Store', 'store')],
                ]
                self.client.send_message(chat_id, text, keyboard(buttons))
            elif rew_type == "MESSAGE":
                self._giveaway_promo_cooldowns.release(uid)
                text = (
                    "🎉 <b>Promo Code Redeemed!</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"{html.escape(rew_msg or '')}"
                )
                buttons = [
                    [('🛍️ Store', 'store')],
                    [('🎁 Giveaways', 'giveaways')],
                ]
                self.client.send_message(chat_id, text, keyboard(buttons))
            else:
                # Default / GIVEAWAY_CHANCE
                gw_id = details.get("giveaway_id")
                gw_name = details.get("giveaway_name") or "Global Giveaway Package"
                chances = details.get("giveaway_chance_count", 1)
                gw_name_safe = html.escape(gw_name)
                ticket_word = "Ticket" if chances == 1 else "Tickets"
                text = (
                    "🎉 <b>Promo Code Redeemed!</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"🎟 <b>Reward:</b> {chances} Free Giveaway {ticket_word}\n"
                    f"🎁 <b>Campaign:</b> {gw_name_safe}"
                    f"{rew_msg_block}\n\n"
                    "Your free chance is now available to use immediately without waiting for cooldown!"
                )
                miniapp_base = self.settings.get_effective_miniapp_url()
                lang = self._get_user_lang(db, chat_id, user)
                buttons = []
                if miniapp_base:
                    if gw_id:
                        buttons.append([{"text": t_btn("open_active_giveaway_miniapp", lang), "web_app": {"url": f"{miniapp_base}/giveaways?id={gw_id}"}}])
                    else:
                        buttons.append([{"text": t_btn("open_giveaways_miniapp", lang), "web_app": {"url": f"{miniapp_base}/giveaways"}}])
                    buttons.append([{"text": t_btn("open_store_miniapp", lang), "web_app": {"url": miniapp_base}}])
                else:
                    if gw_id:
                        buttons.append([(f"🎁 Play {gw_name_safe}", f"giveaway:{gw_id}")])
                    buttons.append([('🎁 All Giveaways', 'giveaways')])
                    buttons.append([('🛍️ Store', 'store')])
                # Stamp/refresh cooldown AFTER successful giveaway redemption so the
                # guard is enforced for the full window on subsequent attempts.
                self._giveaway_promo_cooldowns.set_cooldown(uid, PROMO_GIVEAWAY_COOLDOWN_SECONDS)
                self.client.send_message(chat_id, text, keyboard(buttons))
        else:
            # Redemption failed: release the acquired cooldown so user is not penalized for typos
            self._giveaway_promo_cooldowns.release(uid)
            if details.get("is_discount_code"):
                text = (
                    "🏷️ <b>Order Discount Code</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"{html.escape(msg)}\n\n"
                    "💡 <i>Tip: You can apply discount codes during checkout when purchasing any product!</i>"
                )
                buttons = [
                    [('🛍️ Browse Store', 'store')],
                    [('🎁 Back to Giveaways', 'giveaways')]
                ]
            elif details.get("is_not_found"):
                text = (
                    "❌ <b>Promo Code Not Found</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"The promo code <b>{html.escape(code)}</b> is wrong or does not exist.\n\n"
                    "Please check the spelling and try again with a valid promo code:"
                )
                self._user_states[uid] = {"action": "awaiting_promo_redeem", "created_at": time.time()}
                buttons = [
                    [('🎟️ Try Another Code', 'promo_redeem_prompt')],
                    [('◀️ Back to Giveaways', 'giveaways')]
                ]
            elif details.get("is_exhausted"):
                text = (
                    "⚠️ <b>Promo Code Completely Used</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"{html.escape(msg)}"
                )
                buttons = [
                    [('🎟️ Try Another Code', 'promo_redeem_prompt')],
                    [('🎁 Back to Giveaways', 'giveaways')],
                    [('🛍️ Store', 'store')]
                ]
            else:
                text = (
                    "⚠️ <b>Promo Code Error</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"{html.escape(msg)}\n\n"
                    "Please check the code and try again."
                )
                buttons = [
                    [('🎟️ Try Another Code', 'promo_redeem_prompt')],
                    [('🎁 Back to Giveaways', 'giveaways')]
                ]
            self.client.send_message(chat_id, text, keyboard(buttons))

    def _handle_correction_text(self, db, chat_id: int, order: Order, text: str) -> None:
        """Process customer free-text during active input correction flow.

        Validates and re-submits via FulfillmentService.resubmit_input().
        Security: raw text is NEVER logged.
        """
        product = db.get(Product, order.product_id)
        collector = InputCollectorService(product.product_metadata if product else None)
        required = collector.get_required_fields()

        if not required:
            self.client.send_message(
                chat_id,
                "⚠️ This order does not require input correction. Please contact support.",
                keyboard([[('📦 View Order', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return

        # Validate all required fields from the single correction message.
        # For products with multiple fields, ask for them sequentially using
        # the same correction prompt cycle (re-use pending_input_field concept
        # on the order level by tracking via order.collected_inputs).
        # For simplicity in Phase 4: treat the text as the value for the first
        # not-yet-corrected required field. Since most team_invite products
        # have one required field (email), this covers the common case cleanly.
        # Multi-field correction loops naturally as the customer is re-prompted.
        current_inputs = dict(order.collected_inputs or {})
        pending_field = None
        for f in required:
            # Treat any field as "pending correction" — we re-collect all.
            pending_field = f
            break

        if pending_field is None:
            self.client.send_message(
                chat_id,
                "⚠️ No correctable fields found. Please contact support.",
                keyboard([[('📦 View Order', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return

        result = collector.validate(pending_field, text)
        if not result.ok:
            self.client.send_message(
                chat_id,
                result.error_message or "⚠️ Invalid input. Please try again:",
                keyboard([[('❌ Cancel Correction', f'correction_cancel:{order.id}')]])
            )
            return

        # Build corrected inputs: update only the first pending field;
        # if there are multiple fields, carry over existing values for others.
        corrected = dict(current_inputs)
        corrected[pending_field.name] = result.normalized_value

        # Check if more fields remain after this one
        remaining = [f for f in required if f.name not in corrected or f.name == pending_field.name]
        # Exclude the one we just set
        still_needed = [f for f in required if f.name != pending_field.name and f.name not in corrected]

        if still_needed:
            # Update order's collected_inputs with what we have so far,
            # re-prompt for the next field.
            order.collected_inputs = corrected
            db.commit()
            next_f = still_needed[0]
            product_name = product.name if product else "your product"
            self.client.send_message(
                chat_id,
                InputCollectorService.prompt_for_field(next_f, product_name),
                keyboard([[('❌ Cancel Correction', f'correction_cancel:{order.id}')]])
            )
            return

        # All fields collected — submit correction
        try:
            svc = FulfillmentService(
                db,
                settings=self.settings,
                notifications=NotificationService(db, self.client),
            )
            svc.resubmit_input(order.id, corrected)
        except ValueError as exc:
            self.client.send_message(
                chat_id,
                f"⚠️ {exc}",
                keyboard([[('📦 View Order', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return
        except ProviderError:
            self.client.send_message(
                chat_id,
                "⚠️ Could not submit your correction right now. Please try again shortly.",
                keyboard([[('📦 View Order', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return

        self.client.send_message(
            chat_id,
            "✅ Correction Received\n\n"
            "Your corrected information has been submitted.\n"
            "We will notify you when your order is ready.",
            keyboard([
                [('📦 View Order Status', f'order:{order.id}')],
                [('🛍️ Store Menu', 'store')]
            ])
        )

    def _handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        data = str(callback.get("data") or "")
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        user = callback.get("from") or {}
        if callback_id:
            try:
                if data.startswith("cat_refresh:"):
                    self.client.answer_callback_query(callback_id, text="🔄 Catalog refreshed")
                else:
                    self.client.answer_callback_query(callback_id)
            except TelegramApiError:
                pass
        if not chat_id or not user.get("id"):
            return
        db = self.db_factory()
        should_close = (self.db_factory is SessionLocal)
        try:
            OrderService(db, self.settings).upsert_user(user["id"], user.get("username"), user.get("first_name"), user.get("last_name"), user.get("language_code"))
            # Invalidate any lingering admin state upon receiving unrelated customer callbacks
            if not data.startswith("admin") and data not in ("admin_menu", "admin_pricing"):
                self._admin_states.pop(user["id"], None)
            # Navigation and admin callbacks abandon any active checkout session
            if data in ("store", "orders", "payments", "offers", "giveaways", "account", "support", "admin_menu", "referral_hub") or data.startswith("admin"):
                self._abandon_active_checkout_session(db, user["id"])
            if data == "store":
                self._show_store(chat_id, db, message.get("message_id"))
            elif data.startswith("cat_refresh:"):
                parts = data.split(":")
                cat_id = int(parts[1])
                page = int(parts[2]) if len(parts) > 2 else 1
                self._show_category(chat_id, db, cat_id, message.get("message_id"), page=page, force_refresh=True)
            elif data.startswith("cat_page:"):
                parts = data.split(":")
                cat_id = int(parts[1])
                page = int(parts[2]) if len(parts) > 2 else 1
                self._show_category(chat_id, db, cat_id, message.get("message_id"), page=page, force_refresh=False)
            elif data.startswith("cat:"):
                cat_id = int(data[4:])
                self._show_category(chat_id, db, cat_id, message.get("message_id"), page=1, force_refresh=False)
            elif data.startswith("prod_qty:"):
                parts = data.split(":")
                pid = int(parts[1])
                qty = int(parts[2])
                page = int(parts[3]) if len(parts) > 3 else 1
                self._show_product(chat_id, db, pid, message.get("message_id"), quantity=qty, catalog_page=page)
            elif data.startswith("prod:"):
                parts = data.split(":")
                pid = int(parts[1])
                page = int(parts[2]) if len(parts) > 2 else 1
                self._show_product(chat_id, db, pid, message.get("message_id"), catalog_page=page)
            elif data.startswith("support_purchase:"):
                parts = data.split(":")
                pid = int(parts[1])
                qty = int(parts[2]) if len(parts) > 2 else 1
                product = db.get(Product, pid)
                if (
                    product is None
                    or not product.is_active
                    or not product.store_visible
                    or product.purchase_mode != "SUPPORT_ASSISTED"
                    or not support_purchase_is_available(db, product)
                ):
                    self._send_or_edit(
                        chat_id,
                        message.get("message_id"),
                        "⚠️ This support purchase is no longer available. Please refresh the store.",
                        keyboard([[('🛍️ Store Menu', 'store')]]),
                    )
                    return
                if not (self.settings.support_username or "").strip().lstrip("@"):
                    self._send_or_edit(
                        chat_id,
                        message.get("message_id"),
                        "⚠️ Support contact is currently unavailable. Please try again later.",
                        keyboard([[('🛍️ Store Menu', 'store')]]),
                    )
                    return
                customer = db.scalar(select(User).where(User.telegram_user_id == user["id"]))
                if customer is None:
                    customer = OrderService(db, self.settings).upsert_user(
                        user["id"], user.get("username"), user.get("first_name"),
                        user.get("last_name"), user.get("language_code"),
                    )
                inquiry = create_support_purchase_inquiry(
                    db,
                    customer,
                    product,
                    max(1, min(self.settings.max_product_quantity, qty)),
                )
                db.commit()
                db.refresh(inquiry)
                reference = purchase_inquiry_reference(inquiry.id)
                support_link = support_purchase_url(self.settings.support_username, inquiry.id)
                rows = [
                    [
                        {"text": "💬 Contact Support", "url": support_link}
                        if support_link
                        else self._support_button("💬 Contact Support")
                    ],
                    [("🛍️ Store Menu", "store")],
                ]
                self._send_or_edit(
                    chat_id,
                    message.get("message_id"),
                    f"✅ Purchase request registered: {reference}\n\n"
                    f"Product: {product.display_name}\nQuantity: {inquiry.quantity}\n\n"
                    "Support will confirm availability and the final price before payment, then deliver manually. "
                    "Open Support and send your request reference if the chat does not start automatically.",
                    keyboard(rows),
                )
            elif data.startswith("buy:"):
                parts = data.split(":")
                pid = int(parts[1])
                qty = int(parts[2]) if len(parts) > 2 else 1
                product = db.get(Product, pid)
                if product and product.purchase_mode == "SUPPORT_ASSISTED":
                    self._show_product(
                        chat_id,
                        db,
                        pid,
                        message.get("message_id"),
                        quantity=qty,
                    )
                    return
                session = OrderService(db, self.settings).start_checkout(user["id"], pid, quantity=qty)
                # Phase 4: detect team_invite products that require buyer inputs.
                product = db.get(Product, pid)
                try:
                    collector = InputCollectorService(product.product_metadata if product else None)
                    required_fields = collector.get_required_fields()
                except InputSchemaError as exc:
                    logger.warning(
                        "team_invite_schema_error: product_id=%s error=%s",
                        pid, exc,  # log schema type problem, never customer data
                    )
                    self.client.send_message(
                        chat_id,
                        "⚠️ This product is not yet available for purchase. Please contact support.",
                        keyboard([[('🛍️ Store Menu', 'store')]])
                    )
                    return
                if required_fields:
                    # team_invite: begin sequential input collection before wallet selection.
                    first_field = required_fields[0]
                    session.pending_input_field = first_field.name
                    db.commit()
                    self._send_field_prompt(chat_id, session, first_field, product.display_name if product else "your product")
                else:
                    # CDK or no required inputs: proceed to wallet selection immediately.
                    self._choose_wallet(chat_id, session.id, message.get("message_id"), db=db)
            elif data.startswith("input_confirm:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is None or session.telegram_user_id != user["id"] or session.state != "ACTIVE":
                    self.client.send_message(chat_id, "⚠️ Checkout session is no longer active. Please start again.",
                                             keyboard([[('🛍️ Store Menu', 'store')]]))
                    return
                # Customer confirmed all inputs — proceed to wallet selection.
                self._choose_wallet(chat_id, session.id, message.get("message_id"), db=db)
            elif data.startswith("input_reenter:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is None or session.telegram_user_id != user["id"] or session.state != "ACTIVE":
                    self.client.send_message(chat_id, "⚠️ Session expired. Please start again.",
                                             keyboard([[('🛍️ Store Menu', 'store')]]))
                    return
                # Reset collected inputs and restart from the first field.
                product = db.get(Product, session.product_id)
                collector = InputCollectorService(product.product_metadata if product else None)
                required_fields = collector.get_required_fields()
                session.collected_inputs = {}
                session.pending_input_field = required_fields[0].name if required_fields else None
                db.commit()
                if required_fields:
                    self._send_field_prompt(chat_id, session, required_fields[0], product.name if product else "your product")
                else:
                    self._choose_wallet(chat_id, session.id, message.get("message_id"), db=db)
            elif data.startswith("input_cancel:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is not None and session.telegram_user_id == user["id"]:
                    session.state = "ABANDONED"
                    session.collected_inputs = {}
                    session.pending_input_field = None
                    db.commit()
                self._show_store(chat_id, db)
            elif data.startswith("promo_input:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is None or session.telegram_user_id != user["id"] or session.state != "ACTIVE":
                    self.client.send_message(
                        chat_id,
                        "⚠️ Checkout session is no longer active. Please start again.",
                        keyboard([[('🛍️ Store Menu', 'store')]])
                    )
                    return
                session.pending_input_field = "promocode"
                db.commit()
                self._send_or_edit(
                    chat_id,
                    message.get("message_id"),
                    "🏷️ <b>Apply Promo Code</b>\n━━━━━━━━━━━━━━━━━━━━\nPlease send your coupon / promo code as a text message:",
                    keyboard([[('◀️ Cancel', f'promo_cancel:{session.id}')]])
                )
            elif data.startswith("promo_cancel:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is not None and session.telegram_user_id == user["id"] and session.pending_input_field == "promocode":
                    session.pending_input_field = None
                    db.commit()
                self._choose_wallet(chat_id, session_id, message.get("message_id"), db=db)
            elif data.startswith("promo_remove:"):
                session_id = data.split(":", 1)[1]
                session = db.get(CheckoutSession, session_id)
                if session is not None and session.telegram_user_id == user["id"]:
                    promosvc = PromoCodeService(db, self.settings)
                    promosvc.remove_from_checkout_session(session.id)
                self._choose_wallet(chat_id, session_id, message.get("message_id"), db=db)
            elif data == "promo_redeem_prompt":
                self._prompt_promocode_redemption(chat_id, user, message.get("message_id"))
            elif data.startswith("correction_cancel:"):
                order_id = int(data.split(":", 1)[1])
                order = db.scalar(select(Order).where(Order.id == order_id, Order.user.has(telegram_user_id=user["id"])))
                if order is not None and order.awaiting_input_correction:
                    order.awaiting_input_correction = False
                    db.commit()
                self.client.send_message(
                    chat_id,
                    "ℹ️ Correction Cancelled\n\n"
                    "Your order remains under review. Our team can assist you.\n"
                    "Please contact support if you need help with this order.",
                    keyboard([
                        [('📦 View Order Status', f'order:{order_id}')],
                        [self._support_button('📞 Contact Support')]
                    ])
                )
            elif data.startswith("cancel_pay:"):
                oid = int(data.split(":")[1])
                self._show_cancel_payment_confirm(chat_id, db, user["id"], oid, message.get("message_id"))
            elif data.startswith("cancel_pay_confirm:"):
                oid = int(data.split(":")[1])
                self._handle_cancel_payment_confirm(chat_id, db, user["id"], oid, message.get("message_id"))
            elif data.startswith("wallet:"):
                _, session_id, method = data.split(":", 2)
                session = db.get(CheckoutSession, session_id)
                if session is None or session.telegram_user_id != user["id"]:
                    raise CheckoutError("Checkout session is no longer available")

                if method == "cryptobot":
                    if not PaymentMethodsSettingsService(db).is_enabled("cryptobot", self.settings):
                        self.client.send_message(
                            chat_id,
                            "⚠️ CryptoBot payments are currently disabled.",
                            keyboard([[('🛍️ Store Menu', 'store')]])
                        )
                        return
                    from .providers.cryptobot import CryptoBotProvider
                    session.wallet_method = "cryptobot"
                    db.commit()
                    service = OrderService(db, self.settings)
                    try:
                        service.set_checkout_payment_details(session.id, "cryptobot")
                        order = service.create_order_from_checkout(session.id, None)
                        cryptobot_provider = CryptoBotProvider(self.settings)
                        order, payment, pay_url = service.create_payment_request(
                            order.id, "", cryptobot_provider
                        )
                    except (CheckoutError, ProviderError) as exc:
                        self.client.send_message(
                            chat_id,
                            f"⚠️ {exc}",
                            keyboard([[('🛍️ Store Menu', 'store')]])
                        )
                        return

                    discount_line = (
                        f"Discount:    -{order.discount_amount} {order.currency}\n"
                        if order.discount_amount and order.discount_amount > Decimal("0.00")
                        else ""
                    )
                    pay_btn = {"text": "💎 Pay with CryptoBot", "url": pay_url} if pay_url else ("📦 View Order", f"order:{order.id}")
                    self.client.send_message(
                        chat_id,
                        f"💳 <b>CryptoBot Invoice Created</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"Order ID:    <code>{order.internal_order_id}</code>\n"
                        f"Quantity:    {order.quantity}\n"
                        f"Total EGP:   {payment.amount} {payment.currency}\n"
                        f"Total USDT:  <b>{payment.crypto_amount} {payment.crypto_currency}</b>\n"
                        f"{discount_line}"
                        f"Status:      Waiting for payment\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n\n"
                        f"⚡ Click the button below to complete payment via CryptoBot.\n"
                        f"Your order will be fulfilled automatically upon payment confirmation.",
                        keyboard([
                            [pay_btn],
                            [('📦 View Order Status', f'order:{order.id}')],
                            [('🛍️ Store Menu', 'store')]
                        ])
                    )
                    return

                if not PaymentMethodsSettingsService(db).is_enabled(method, self.settings):
                    self.client.send_message(
                        chat_id,
                        "⚠️ Sha7nawy payments are currently disabled.",
                        keyboard([[('🛍️ Store Menu', 'store')]])
                    )
                    return
                session.wallet_method = method
                db.commit()
                self.client.send_message(
                    chat_id,
                    "📱 Send the 11-digit wallet number that should authorize this payment.\n\nYour number is used only to create this payment request.",
                    keyboard([[('◀️ Cancel & Back to Store', 'store')]])
                )
            elif data == "orders":
                self._show_orders(chat_id, db, user["id"], message.get("message_id"))
            elif data.startswith("order:"):
                self._show_order(chat_id, db, user["id"], int(data[6:]), message.get("message_id"))
            elif data == "payments":
                self._show_payments(chat_id, message.get("message_id"))
            elif data == "wallet":
                self._show_wallet(chat_id, db, user, message.get("message_id"))
            elif data == "wallet:deposit":
                self._handle_wallet_deposit_init(chat_id, db, user, message.get("message_id"))
            elif data.startswith("wallet:dep_amt:"):
                self._handle_wallet_deposit_amount(chat_id, db, user, data[len("wallet:dep_amt:"):], message.get("message_id"))
            elif data.startswith("wallet:dep_method:"):
                self._handle_wallet_deposit_method(chat_id, db, user, data[len("wallet:dep_method:"):], message.get("message_id"))
            elif data.startswith("wallet:dep_refresh:"):
                self._handle_wallet_deposit_refresh(chat_id, db, user, int(data[len("wallet:dep_refresh:"):]), message.get("message_id"))
            elif data.startswith("wallet:dep_cancel:"):
                self._handle_wallet_deposit_cancel(chat_id, db, user, int(data[len("wallet:dep_cancel:"):]), message.get("message_id"))
            elif data == "tickets":
                self._show_tickets(chat_id, db, user, message.get("message_id"))
            elif data == "luck":
                self._show_luck(chat_id, db, user, message.get("message_id"))
            elif data == "offers":
                self._show_offers(chat_id, message.get("message_id"), db=db)
            elif data == "giveaways":
                self._show_giveaways(chat_id, db=db, message_id=message.get("message_id"))
            elif data.startswith("giveaway:pick:"):
                parts = data.split(":")
                if len(parts) == 4 and parts[2].isdigit() and parts[3].isdigit():
                    self._handle_giveaway_ticket_pick(chat_id, db, user, int(parts[2]), int(parts[3]), message.get("message_id"))
                else:
                    self._show_giveaways(chat_id, db=db, message_id=message.get("message_id"))
            elif data.startswith("giveaway:"):
                gw_id_str = data[len("giveaway:"):]
                if gw_id_str.isdigit():
                    self._show_giveaway_detail(chat_id, db, user, int(gw_id_str), message.get("message_id"))
                else:
                    self._show_giveaways(chat_id, db=db, message_id=message.get("message_id"))
            elif data == "account":
                self._show_account(chat_id, db, user, message.get("message_id"))
            elif data == "referral_hub":
                self._show_referral_hub(chat_id, db, user, message.get("message_id"))
            elif data.startswith("ref_open:"):
                self._show_lucky_box_picker(chat_id, db, user, data.split(":")[1], message.get("message_id"))
            elif data.startswith("ref_pick:"):
                parts = data.split(":")
                self._handle_lucky_box_pick(chat_id, db, user, int(parts[1]), int(parts[2]), message.get("message_id"))
            elif data == "support":
                self._show_support(chat_id, message.get("message_id"))
            elif data == "noop":
                pass
            elif data == "admin_menu" and self._is_admin(user["id"]):
                self._show_admin_menu(chat_id, message.get("message_id"), admin_uid=user["id"])
            elif data in {"admin:dashboard", "admin:dashboard_auth"} and self._is_admin(user["id"]):
                admin_uid = user["id"]
                db_ticket = self.db_factory()
                try:
                    from .services.admin_auth import create_telegram_login_ticket
                    _rec, _raw_ticket, _login_url = create_telegram_login_ticket(
                        db=db_ticket,
                        telegram_user_id=admin_uid,
                        settings=self.settings,
                    )
                    base_url = self.settings.admin_dashboard_url.rstrip("/")
                    web_app_url = f"{base_url}/telegram-auth?ticket={_raw_ticket}"
                    self.client.send_message(
                        chat_id,
                        "🖥 <b>لوحة التحكم</b>\n\nاضغط على الزر أدناه لفتح لوحة التحكم مباشرة داخل تليجرام:\n(الرابط صالح لمرة واحدة لمدة 90 ثانية)",
                        keyboard([[{"text": "🚀 فتح لوحة التحكم", "web_app": {"url": web_app_url}}], [("◀️ رجوع", "admin_menu")]]),
                    )
                except Exception as exc:
                    self.client.send_message(chat_id, f"⚠️ تعذر إنشاء رابط الدخول: {exc}")
                finally:
                    db_ticket.close()
            elif data == "admin:sync" and self._is_admin(user["id"]):
                # Phase 5C: global sync redirects to provider selection
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data == "admin_pricing" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_pricing_settings(chat_id, db, message.get("message_id"))
            elif data == "admin:pricing:markup" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_markup_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                text = (
                    "📈 Edit Default Markup\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Markup: {info['markup_value']}%\n\n"
                    "Please send the new markup percentage (e.g. 20 or 25.5):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:pricing:min_profit" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_min_profit_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                text = (
                    "💵 Edit Minimum Profit\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Minimum Profit: {info['min_profit_egp']} EGP\n\n"
                    "Please send the minimum profit in EGP (e.g. 50 or 0):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:pricing:fee" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_gateway_fee_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                text = (
                    "💳 Edit Estimated Gateway Fee\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Gateway Fee: {info['estimated_gateway_fee_percent']}%\n\n"
                    "Please send the estimated fee percentage (e.g. 3.0 or 2.5):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:pricing:reserve" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_risk_reserve_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                text = (
                    "🛡️ Edit Risk Reserve\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Risk Reserve: {info['risk_reserve_egp']} EGP\n\n"
                    "Please send the risk reserve buffer in EGP (e.g. 10 or 0):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:pricing:manual_fx" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_manual_fx_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                cur_rate = info.get("manual_usd_to_egp_rate") or "Not set"
                text = (
                    "📌 <b>Set Manual USD/EGP Exchange Rate</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Manual Rate: <b>{cur_rate} EGP</b>\n\n"
                    "Please send the manual exchange rate in EGP (e.g. 50.00 or 49.50):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:pricing:refresh_fx" and self._is_admin(user["id"]):
                from .services.exchange_rate_service import ExchangeRateService
                try:
                    refreshed = ExchangeRateService(db, self.settings).refresh_live_rate(user["id"])
                    self.client.send_message(
                        chat_id,
                        f"✅ Live USD/EGP rate successfully refreshed from provider: <b>{refreshed:.2f} EGP</b>"
                    )
                except Exception as exc:
                    self.client.send_message(
                        chat_id,
                        f"⚠️ Failed to refresh live exchange rate: {exc}"
                    )
                self._render_pricing_settings(chat_id, db, message.get("message_id"))
            elif data == "admin:pricing:toggle_mode" and self._is_admin(user["id"]):
                ps = PricingSettingsService(db)
                cur = ps.get_current()
                cur_mode = (cur.rate_mode if cur else "MANUAL").upper()
                new_mode = "AUTO_LIVE" if cur_mode == "MANUAL" else "MANUAL"
                try:
                    ps.update(admin_telegram_id=user["id"], rate_mode=new_mode, settings=self.settings)
                    self.client.send_message(
                        chat_id,
                        f"⚙️ Active USD/EGP rate mode switched to: <b>{new_mode}</b>"
                    )
                except Exception as exc:
                    self.client.send_message(chat_id, f"⚠️ Failed to switch rate mode: {exc}")
                self._render_pricing_settings(chat_id, db, message.get("message_id"))
            elif data == "admin:pricing:spread" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {"action": "awaiting_spread_input", "created_at": time.time()}
                ps = PricingSettingsService(db)
                info = ps.describe(self.settings)
                cur_spread = info.get("admin_spread_egp", Decimal("0.00"))
                text = (
                    "📊 <b>Set Admin Spread for AUTO_LIVE Mode</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Current Spread: <b>{cur_spread:+} EGP</b>\n\n"
                    "Please send the spread buffer in EGP to add to the live feed rate (e.g. 1.50 or -0.50 or 0):"
                )
                self._send_or_edit(chat_id, message.get("message_id"), text, keyboard([[('◀️ Cancel', 'admin_pricing')]]))
            elif data == "admin:promotions" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_admin_promotions(chat_id, db, message.get("message_id"))
            elif data == "admin:promotions:edit" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {
                    "action": "awaiting_promotions_text",
                    "created_at": time.time(),
                }
                prompt_text = (
                    "🏷️ <b>Edit Promotions Text</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "Please send the new promotions message to display to customers:\n\n"
                    "💡 <i>Maximum 3500 characters.</i>"
                )
                self._send_or_edit(
                    chat_id,
                    message.get("message_id"),
                    prompt_text,
                    keyboard([[("◀️ Cancel", "admin:promotions")]])
                )
            elif data == "admin:promotions:confirm" and self._is_admin(user["id"]):
                state = self._admin_states.pop(user["id"], None)
                if state and state.get("action") == "confirm_promotions_text" and state.get("text"):
                    try:
                        PromotionsService(db).update_text(state["text"], admin_user_id=user["id"])
                        self._send_or_edit(
                            chat_id,
                            message.get("message_id"),
                            "✅ Promotions text updated successfully!\n\nCustomers viewing the Promotions section will now see the new text immediately.",
                            keyboard([
                                [('🏷️ View Promotions', 'admin:promotions')],
                                [('◀️ Admin Menu', 'admin_menu')],
                            ])
                        )
                    except Exception as exc:
                        self._send_or_edit(
                            chat_id,
                            message.get("message_id"),
                            f"⚠️ Failed to update promotions text: {exc}",
                            keyboard([[("◀️ Back to Promotions", "admin:promotions")]])
                        )
                else:
                    self._send_or_edit(
                        chat_id,
                        message.get("message_id"),
                        "⚠️ Promotion edit session expired or invalid. Please try again.",
                        keyboard([[("◀️ Back to Promotions", "admin:promotions")]])
                    )
            elif data == "admin:promotions:reset" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                PromotionsService(db).reset_text(admin_user_id=user["id"])
                self._render_admin_promotions(chat_id, db, message.get("message_id"))
            # ── Admin Customer Notification Callbacks ───
            elif data == "admin:custnotify" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_customer_notifications_menu(chat_id, db, message.get("message_id"))
            elif data == "admin:custnotify:toggle" and self._is_admin(user["id"]):
                self._toggle_customer_notifications(chat_id, db, user["id"], message.get("message_id"))
            elif data == "admin:custnotify:synctopic" and self._is_admin(user["id"]):
                self._sync_customer_notifications_topic(chat_id, db, user["id"], message.get("message_id"))
            # ── Admin Giveaway Management Callbacks ────
            elif data == "admin:giveaways" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_admin_giveaways_menu(chat_id, db, message.get("message_id"))
            elif data == "admin:gw:create_start" and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_admin_gw_product_select(chat_id, db, user["id"], 1, message.get("message_id"))
            elif data.startswith("admin:gw:create_prod_page:") and self._is_admin(user["id"]):
                page_str = data.split(":")[3]
                page = int(page_str) if page_str.isdigit() else 1
                self._render_admin_gw_product_select(chat_id, db, user["id"], page, message.get("message_id"))
            elif data.startswith("admin:gw:sel_prod:") and self._is_admin(user["id"]):
                pid = int(data.split(":")[3])
                self._handle_admin_gw_select_product(chat_id, db, user["id"], pid, message.get("message_id"))
            elif data == "admin:gw:skip_desc" and self._is_admin(user["id"]):
                self._handle_admin_gw_skip_desc(chat_id, user["id"], message.get("message_id"))
            elif data.startswith("admin:gw:dur:") and self._is_admin(user["id"]):
                hours = int(data.split(":")[3])
                self._handle_admin_gw_duration_select(chat_id, db, user["id"], hours, message.get("message_id"))
            elif data.startswith("admin:gw:sched:") and self._is_admin(user["id"]):
                parts = data.split(":")
                delay_h = int(parts[3])
                dur_h = int(parts[4])
                self._handle_admin_gw_schedule_select(chat_id, db, user["id"], delay_h, dur_h, message.get("message_id"))
            elif data.startswith("admin:gw:create_confirm:") and self._is_admin(user["id"]):
                action_type = data.split(":")[3]
                self._handle_admin_gw_create_confirm(chat_id, db, user["id"], action_type, message.get("message_id"))
            elif data.startswith("admin:gw:list:") and self._is_admin(user["id"]):
                page_str = data.split(":")[3]
                page = int(page_str) if page_str.isdigit() else 1
                self._render_admin_giveaway_list(chat_id, db, page, message.get("message_id"))
            elif data.startswith("admin:gw:manage:") and self._is_admin(user["id"]):
                parts = data.split(":")
                gw_id = int(parts[3])
                page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 1
                self._render_admin_giveaway_detail(chat_id, db, gw_id, page, message.get("message_id"))
            elif data.startswith("admin:gw:pause:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._handle_admin_gw_pause(chat_id, db, user["id"], gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:resume:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._handle_admin_gw_resume(chat_id, db, user["id"], gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:activate:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._handle_admin_gw_activate_scheduled(chat_id, db, user["id"], gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:end_conf:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._render_admin_gw_end_confirm(chat_id, db, gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:end:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._handle_admin_gw_end(chat_id, db, user["id"], gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:cancel_conf:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._render_admin_gw_cancel_confirm(chat_id, db, gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:cancel:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._handle_admin_gw_cancel(chat_id, db, user["id"], gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:stats:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._render_admin_gw_stats(chat_id, db, gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:winners:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._render_admin_gw_winners(chat_id, db, gw_id, message.get("message_id"))
            elif data.startswith("admin:gw:tickets:") and self._is_admin(user["id"]):
                gw_id = int(data.split(":")[3])
                self._render_admin_gw_tickets(chat_id, db, gw_id, message.get("message_id"))
            elif data == "admin:broadcast" and self._is_admin(user["id"]):
                self._admin_states[user["id"]] = {
                    "action": "awaiting_broadcast_text",
                    "created_at": time.time(),
                }
                prompt_text = (
                    "📢 <b>Broadcast Announcement</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "Please send the message you want to broadcast to all customers.\n\n"
                    "💡 <i>You can use standard text or HTML formatting. A confirmation step will appear before sending.</i>"
                )
                self._send_or_edit(
                    chat_id,
                    message.get("message_id"),
                    prompt_text,
                    keyboard([[("◀️ Cancel", "admin_menu")]])
                )
            elif data == "admin:broadcast:confirm" and self._is_admin(user["id"]):
                state = self._admin_states.pop(user["id"], None)
                if state and state.get("action") == "broadcast_confirm" and state.get("text"):
                    self._execute_broadcast(db, chat_id, user["id"], state["text"], message.get("message_id"))
                else:
                    self._send_or_edit(
                        chat_id,
                        message.get("message_id"),
                        "⚠️ Broadcast session expired or invalid. Please try again.",
                        keyboard([[("◀️ Admin Menu", "admin_menu")]])
                    )
            # ── Phase 5C: Legacy global callbacks → redirect to provider selection ────
            # Recognized for stale-message compatibility; no longer perform global ops.
            elif data in ("admin:sync", "admin:price_cancel", "admin:visibility_cancel") and self._is_admin(user["id"]):
                self._admin_states.pop(user["id"], None)
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:price_page:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:hide_page:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:show_page:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:reorder:") and self._is_admin(user["id"]):
                page_str = data[len("admin:reorder:"):]
                page = int(page_str) if page_str.isdigit() else 1
                self._render_admin_reorder_list(chat_id, db, page, message.get("message_id"))
            elif data.startswith("admin:change_price:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:price_confirm:") and self._is_admin(user["id"]):
                parts = data.split(":")
                pid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
                state = self._admin_states.get(user["id"])
                if state and state.get("action") == "confirm_price_change" and state.get("product_id") == pid:
                    slug = state.get("slug")
                    if not slug:
                        prod = db.get(Product, pid)
                        slug = prod.provider.slug if prod and prod.provider else "insightx"
                    self._handle_catmgr_price_confirm_click(chat_id, db, pid, slug, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:hide_product:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:show_product:") and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:reorder_sel:") and self._is_admin(user["id"]):
                parts = data.split(":")
                pid = int(parts[2]) if len(parts) > 2 else 0
                page = int(parts[3]) if len(parts) > 3 else 1
                self._render_admin_reorder_selected(chat_id, db, pid, page, message.get("message_id"))
            elif data.startswith("admin:reorder_move:") and self._is_admin(user["id"]):
                parts = data.split(":")
                pid = int(parts[2]) if len(parts) > 2 else 0
                direction = parts[3] if len(parts) > 3 else "up"
                page = int(parts[4]) if len(parts) > 4 else 1
                self._handle_admin_reorder_move_click(chat_id, db, pid, direction, page, user["id"], message.get("message_id"))
            elif data.startswith("admin:reorder_pos:") and self._is_admin(user["id"]):
                parts = data.split(":")
                pid = int(parts[2]) if len(parts) > 2 else 0
                new_pos = int(parts[3]) if len(parts) > 3 else 1
                page = int(parts[4]) if len(parts) > 4 else 1
                self._handle_admin_reorder_pos_click(chat_id, db, pid, new_pos, page, user["id"], message.get("message_id"))
            # ── Phase 5B: Admin Provider Catalog Management (Manage Products) ────
            elif data == "admin:catmgr" and self._is_admin(user["id"]):
                self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_pub_confirm:") and self._is_admin(user["id"]):
                # MUST be checked before admin:catmgr_pub: to avoid prefix collision
                parts = data.split(":")
                # format: admin:catmgr_pub_confirm:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_publish(chat_id, db, pid, slug, page, user["id"], message.get("message_id"), confirmed=True)
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_pub:") and self._is_admin(user["id"]):
                parts = data.split(":")
                # format: admin:catmgr_pub:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_publish(chat_id, db, pid, slug, page, user["id"], message.get("message_id"), confirmed=False)
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_hide:") and self._is_admin(user["id"]):
                parts = data.split(":")
                # format: admin:catmgr_hide:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_hide(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_prod:") and self._is_admin(user["id"]):
                parts = data.split(":")
                # format: admin:catmgr_prod:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._render_catmgr_product_detail(chat_id, db, pid, slug, page, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_rename:") and self._is_admin(user["id"]):
                parts = data.split(":")
                # format: admin:catmgr_rename:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_rename_prompt(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_resetname:") and self._is_admin(user["id"]):
                parts = data.split(":")
                # format: admin:catmgr_resetname:<id>:<slug>:<page>
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_reset_name(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data == "admin:catmgr_nameconf" and self._is_admin(user["id"]):
                self._handle_catmgr_rename_confirm_click(chat_id, db, user["id"], message.get("message_id"))
            # ── Phase 5C: Provider Catalog Menu & product-management actions ────
            elif data.startswith("admin:catmgr_menu:") and self._is_admin(user["id"]):
                # format: admin:catmgr_menu:<slug>
                slug = data[len("admin:catmgr_menu:"):]
                if slug:
                    self._render_catmgr_provider_menu(chat_id, db, slug, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_prod_price:") and self._is_admin(user["id"]):
                # format: admin:catmgr_prod_price:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_prod_price_prompt(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_prod_resetprice:") and self._is_admin(user["id"]):
                # format: admin:catmgr_prod_resetprice:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 5:
                    try:
                        pid  = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_prod_reset_price(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_price:") and self._is_admin(user["id"]):
                # format: admin:catmgr_price:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 4:
                    try:
                        slug = parts[2]; page = max(1, int(parts[3]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._render_catmgr_price_list(chat_id, db, slug, page, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_chprice:") and self._is_admin(user["id"]):
                # format: admin:catmgr_chprice:<id>:<slug>
                parts = data.split(":")
                if len(parts) == 4:
                    try:
                        pid = int(parts[2]); slug = parts[3]
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_change_price_click(chat_id, db, pid, slug, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_priceconf:") and self._is_admin(user["id"]):
                # format: admin:catmgr_priceconf:<id>:<slug> or admin:catmgr_priceconf:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) >= 4:
                    try:
                        pid = int(parts[2])
                        slug = parts[3]
                        page = max(1, int(parts[4])) if len(parts) >= 5 else 1
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_price_confirm_click(chat_id, db, pid, slug, user["id"], message.get("message_id"), page=page)
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_price_cancel:") and self._is_admin(user["id"]):
                # format: admin:catmgr_price_cancel:<slug>
                slug = data[len("admin:catmgr_price_cancel:"):]
                self._admin_states.pop(user["id"], None)
                self._render_catmgr_provider_menu(chat_id, db, slug, message.get("message_id"))
            elif data.startswith("admin:catmgr_hide_list:") and self._is_admin(user["id"]):
                # format: admin:catmgr_hide_list:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 4:
                    try:
                        slug = parts[2]; page = max(1, int(parts[3]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._render_catmgr_hide_list(chat_id, db, slug, page, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_hide_do:") and self._is_admin(user["id"]):
                # format: admin:catmgr_hide_do:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 5:
                    try:
                        pid = int(parts[2]); slug = parts[3]; page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_hide_do(chat_id, db, pid, slug, page, user["id"], message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_show_list:") and self._is_admin(user["id"]):
                # format: admin:catmgr_show_list:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 4:
                    try:
                        slug = parts[2]; page = max(1, int(parts[3]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._render_catmgr_show_list(chat_id, db, slug, page, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_show_do:") and self._is_admin(user["id"]):
                # format: admin:catmgr_show_do:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 5:
                    try:
                        pid = int(parts[2]); slug = parts[3]; page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_show_do(chat_id, db, pid, slug, page, user["id"], message.get("message_id"), confirmed=False)
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif data.startswith("admin:catmgr_show_confirm:") and self._is_admin(user["id"]):
                # format: admin:catmgr_show_confirm:<id>:<slug>:<page>
                parts = data.split(":")
                if len(parts) == 5:
                    try:
                        pid = int(parts[2]); slug = parts[3]; page = max(1, int(parts[4]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._handle_catmgr_show_do(chat_id, db, pid, slug, page, user["id"], message.get("message_id"), confirmed=True)
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            elif (data.startswith("admin:catmgr_reorder:") or data.startswith("admin:catmgr_reorder_sel:") or data.startswith("admin:catmgr_reorder_move:") or data.startswith("admin:catmgr_reorder_pos:")) and self._is_admin(user["id"]):
                self._render_admin_reorder_list(chat_id, db, 1, message.get("message_id"))
            elif data.startswith("admin:catmgr_sync:") and self._is_admin(user["id"]):
                # format: admin:catmgr_sync:<slug>
                slug = data[len("admin:catmgr_sync:"):]
                if slug:
                    self._handle_catmgr_sync(chat_id, db, slug, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            # ── Phase 5B: admin:catmgr:<slug>:<page> (Manage Products list) ────
            elif data.startswith("admin:catmgr:") and self._is_admin(user["id"]):
                # format: admin:catmgr:<slug>:<page>
                # Note: checked AFTER all admin:catmgr_* prefixes
                parts = data.split(":")
                if len(parts) == 4:
                    try:
                        slug = parts[2]
                        page = max(1, int(parts[3]))
                    except (ValueError, IndexError):
                        self._render_catmgr_providers(chat_id, db, message.get("message_id"))
                    else:
                        self._render_catmgr_product_list(chat_id, db, slug, page, message.get("message_id"))
                else:
                    self._render_catmgr_providers(chat_id, db, message.get("message_id"))
            # ── Catalog Approvals ────
            elif data.startswith("admin:approvals:") and self._is_admin(user["id"]):
                page_str = data[len("admin:approvals:"):]
                page = int(page_str) if page_str.isdigit() else 1
                self._render_admin_approvals_list(chat_id, db, page=page, message_id=message.get("message_id"))
            elif data.startswith("admin:catmgr_approvals:") and self._is_admin(user["id"]):
                parts = data.split(":")
                slug = parts[2] if len(parts) > 2 else None
                page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
                self._render_admin_approvals_list(chat_id, db, page=page, message_id=message.get("message_id"), slug=slug)
            elif data.startswith("admin:approval_view:") and self._is_admin(user["id"]):
                parts = data.split(":")
                change_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
                back_slug = parts[3] if len(parts) > 3 and parts[3] else None
                if change_id is not None:
                    self._render_admin_approval_detail(chat_id, db, change_id, user["id"], message.get("message_id"), back_slug=back_slug)
                else:
                    self._render_admin_approvals_list(chat_id, db, message_id=message.get("message_id"))
            elif data.startswith("admin:approve:") and self._is_admin(user["id"]):
                parts = data.split(":")
                change_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
                back_slug = parts[3] if len(parts) > 3 and parts[3] else None
                if change_id is not None:
                    self._handle_admin_approval_decision(chat_id, db, change_id, approve=True, admin_user_id=user["id"], message_id=message.get("message_id"), back_slug=back_slug)
            elif data.startswith("admin:reject:") and self._is_admin(user["id"]):
                parts = data.split(":")
                change_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
                back_slug = parts[3] if len(parts) > 3 and parts[3] else None
                if change_id is not None:
                    self._handle_admin_approval_decision(chat_id, db, change_id, approve=False, admin_user_id=user["id"], message_id=message.get("message_id"), back_slug=back_slug)
            # ── End Phase 5B / 5C ───────────────────────────────────────────────
        except Exception as exc:
            logger.exception("telegram_callback_failed")
            self.client.send_message(chat_id, f"⚠️ {exc if isinstance(exc, CheckoutError) else 'Please try again.'}")
        finally:
            if should_close:
                db.close()

    # ===========================================================================
    # Phase 5C: Provider Catalog Menu & provider-scoped product management
    # ===========================================================================

    def _render_catmgr_provider_menu(
        self, chat_id: int, db, slug: str, message_id: int | None = None
    ) -> None:
        """Show the provider-scoped management hub after selecting a catalog."""
        prov = db.scalar(select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True)))
        if prov is None:
            self._render_catmgr_providers(chat_id, db, message_id)
            return

        all_products = list(db.scalars(
            select(Product).where(Product.is_active.is_(True), Product.provider_id == prov.id)
        ))
        buyable  = sum(1 for p in all_products if p.store_visible and p.availability)
        unavail  = sum(1 for p in all_products if p.store_visible and not p.availability)
        hidden   = sum(1 for p in all_products if not p.store_visible)

        stats = f"\u2705 {buyable} buyable"
        if unavail:
            stats += f"  \u26a0\ufe0f {unavail} unavailable"
        if hidden:
            stats += f"  \U0001f648 {hidden} hidden"

        text = (
            f"\U0001f4e6 {prov.name} Catalog\n"
            f"\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
            f"{stats}"
        )
        from .services.catalog_approval_service import CatalogApprovalService
        prov_pending = CatalogApprovalService(db).count_pending_changes(provider_id=prov.id)
        approvals_btn_label = f"🔔 Pending Approvals ({prov_pending})" if prov_pending > 0 else "🔔 Pending Approvals"

        buttons = [
            [(approvals_btn_label, f'admin:catmgr_approvals:{slug}:1')],
            [('\U0001f4b0 Change Price', f'admin:catmgr_price:{slug}:1')],
            [('\U0001f648 Hide Product', f'admin:catmgr_hide_list:{slug}:1'), ('\U0001f441 Show Product', f'admin:catmgr_show_list:{slug}:1')],
            [('\U0001f4cb Manage Products', f'admin:catmgr:{slug}:1')],
            [('\U0001f504 Sync This Catalog', f'admin:catmgr_sync:{slug}')],
            [('\u25c0\ufe0f Catalogs', 'admin:catmgr'), ('\u25c0\ufe0f Admin Menu', 'admin_menu')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    # ---------------------------------------------------------------------------
    # Phase 5C: provider-scoped Change Price
    # ---------------------------------------------------------------------------

    def _render_catmgr_price_list(
        self, chat_id: int, db, slug: str, page: int = 1, message_id: int | None = None
    ) -> None:
        """List all active products for a provider so the admin can pick one to reprice."""
        prov = db.scalar(select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True)))
        if prov is None:
            self._render_catmgr_providers(chat_id, db, message_id)
            return

        products = list(db.scalars(
            select(Product)
            .where(Product.is_active.is_(True), Product.provider_id == prov.id)
            .order_by(Product.name)
        ))
        back_btn = [('\u25c0\ufe0f Back', f'admin:catmgr_menu:{slug}')]
        if not products:
            self._send_or_edit(chat_id, message_id,
                               f"\U0001f4e6 No Products\n\nNo products found for {prov.name}.",
                               keyboard([back_btn]))
            return

        total_pages = max(1, math.ceil(len(products) / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))
        page_items = products[(page - 1) * ADMIN_PAGE_SIZE: page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            rows.append([(f"{prod.name} \u2014 {price} {prod.currency}",
                           f"admin:catmgr_chprice:{prod.id}:{slug}", emoji_id)])
        rows.extend(self._build_pagination_rows(page, total_pages, f"admin:catmgr_price:{slug}", f"admin:catmgr_menu:{slug}"))
        self._send_or_edit(chat_id, message_id,
                           f"\U0001f4b0 {prov.name} \u2014 Product Prices\n\nChoose a product:",
                           keyboard(rows))

    def _handle_catmgr_change_price_click(
        self, chat_id: int, db, product_id: int, slug: str, admin_user_id: int,
        message_id: int | None = None
    ) -> None:
        """Enter price-change flow for a provider-owned product."""
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(chat_id, message_id,
                               "\u26a0\ufe0f Product not found or provider mismatch.\n\nThe catalog may have changed.",
                               keyboard([[('\u25c0\ufe0f Back', f'admin:catmgr_price:{slug}:1'),
                                          ('\u25c0\ufe0f Catalog', 'admin:catmgr')]]))
            return

        current_price = resolve_final_price(product)
        cost_usdt = self._extract_product_cost_usdt(db, product)
        self._admin_states[admin_user_id] = {
            "action": "awaiting_price_input",
            "product_id": product.id,
            "product_name": product.name,
            "current_price": current_price,
            "currency": product.currency,
            "cost_usdt": cost_usdt,
            "slug": slug,
            "chat_id": chat_id,
            "message_id": message_id,
            "created_at": time.time(),
        }
        cost_line = f"Original price:\n{cost_usdt} USDT\n\n" if cost_usdt is not None else ""
        text = (
            f"\U0001f4b0 Change Price\n\n"
            f"{product.name}\n\n"
            f"Current price:\n"
            f"{current_price} {product.currency}\n\n"
            f"{cost_line}"
            f"Send the new price:"
        )
        self._send_or_edit(chat_id, message_id, text,
                           keyboard([[('\u274c Cancel', f'admin:catmgr_price_cancel:{slug}')]]))

    def _handle_catmgr_price_confirm_click(
        self, chat_id: int, db, product_id: int, slug: str, admin_user_id: int,
        message_id: int | None = None, page: int = 1
    ) -> None:
        """Confirm and apply the pending price change for a provider-owned product."""
        state = self._admin_states.get(admin_user_id)
        if not state or state.get("action") != "confirm_price_change" or state.get("product_id") != product_id:
            self._send_or_edit(chat_id, message_id,
                               "⚠️ No active pending price change found.\n\nPlease select a product and try again.",
                               keyboard([[('◀️ Back', f'admin:catmgr_prod:{product_id}:{slug}:{page}'),
                                          ('◀️ Catalog', 'admin:catmgr')]]))
            return

        # Server-side ownership re-check before mutation
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._admin_states.pop(admin_user_id, None)
            self._send_or_edit(chat_id, message_id,
                               "⚠️ Product state changed.\n\nPlease try again.",
                               keyboard([[('◀️ Back', f'admin:catmgr:{slug}:{page}')]]))
            return

        from_prod_detail = state.get("from_prod_detail", False)
        page = state.get("page", page)
        new_price = state["new_price"]
        old_price = state["current_price"]
        currency  = state["currency"]
        catalog   = CatalogService(db, settings=self.settings)
        try:
            product, _ = catalog.set_price_override(product_id, new_price)
        except ValueError as exc:
            self._admin_states.pop(admin_user_id, None)
            back_err_cb = f'admin:catmgr_prod:{product_id}:{slug}:{page}' if from_prod_detail else f'admin:catmgr_price:{slug}:1'
            self._send_or_edit(chat_id, message_id, f"⚠️ Cannot set price: {exc}",
                               keyboard([[('◀️ Back', back_err_cb)]]))
            return

        self._admin_states.pop(admin_user_id, None)
        if from_prod_detail:
            buttons = [
                [('📦 View in Catalog', f'admin:catmgr_prod:{product.id}:{slug}:{page}')],
                [('📋 Manage Products', f'admin:catmgr:{slug}:{page}')],
                [('◀️ Admin Menu', 'admin_menu')],
            ]
        else:
            buttons = [
                [('◀️ Back to Prices', f'admin:catmgr_price:{slug}:{page}')],
                [('◀️ Provider Menu', f'admin:catmgr_menu:{slug}')],
            ]

        self._send_or_edit(
            chat_id, message_id,
            f"✅ <b>Price Updated Successfully!</b>\n\n"
            f"Product: <b>{product.display_name}</b>\n"
            f"Price: <b>{old_price} {currency} ➔ {new_price} {currency}</b>\n\n"
            f"The new price is now active across the customer Store.",
            keyboard(buttons)
        )

    # ---------------------------------------------------------------------------
    # Phase 5C: provider-scoped Hide Product
    # ---------------------------------------------------------------------------

    def _render_catmgr_hide_list(
        self, chat_id: int, db, slug: str, page: int = 1, message_id: int | None = None
    ) -> None:
        """List currently visible products for a provider so admin can pick one to hide."""
        prov = db.scalar(select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True)))
        if prov is None:
            self._render_catmgr_providers(chat_id, db, message_id)
            return

        products = list(db.scalars(
            select(Product)
            .where(Product.is_active.is_(True), Product.store_visible.is_(True),
                   Product.provider_id == prov.id)
            .order_by(Product.name)
        ))
        back_btn = [('\u25c0\ufe0f Back', f'admin:catmgr_menu:{slug}')]
        if not products:
            self._send_or_edit(chat_id, message_id,
                               f"\U0001f441 No Visible Products\n\nAll {prov.name} products are currently hidden.",
                               keyboard([back_btn]))
            return

        total_pages = max(1, math.ceil(len(products) / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))
        page_items = products[(page - 1) * ADMIN_PAGE_SIZE: page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            rows.append([(f"{prod.name} \u2014 {price} {prod.currency}",
                           f"admin:catmgr_hide_do:{prod.id}:{slug}:{page}", emoji_id)])
        rows.extend(self._build_pagination_rows(
            page, total_pages, f"admin:catmgr_hide_list:{slug}", f"admin:catmgr_menu:{slug}"))
        self._send_or_edit(chat_id, message_id,
                           f"\U0001f441 {prov.name} \u2014 Visible Products\n\nChoose a product to hide:",
                           keyboard(rows))

    def _handle_catmgr_hide_do(
        self, chat_id: int, db, product_id: int, slug: str, page: int,
        admin_user_id: int, message_id: int | None = None
    ) -> None:
        """Hide a provider-owned product after server-side ownership verification."""
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(chat_id, message_id,
                               "\u26a0\ufe0f Product not found or provider mismatch.\n\nThe catalog may have changed.",
                               keyboard([[('\u25c0\ufe0f Back', f'admin:catmgr_hide_list:{slug}:{page}'),
                                          ('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')]]))
            return

        if not product.store_visible:
            self._send_or_edit(chat_id, message_id,
                               f"\u2139\ufe0f Already hidden.\n\n{product.name}",
                               keyboard([[('\u25c0\ufe0f Back', f'admin:catmgr_hide_list:{slug}:1'),
                                          ('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')]]))
            return

        catalog = CatalogService(db, settings=self.settings)
        catalog.set_product_visibility(product_id, visible=False, admin_telegram_id=admin_user_id)
        self._send_or_edit(
            chat_id, message_id,
            f"\U0001f648 Product Hidden\n\n{product.name}\n\nCustomers will no longer see this product.",
            keyboard([
                [('\u25c0\ufe0f Back to Visible Products', f'admin:catmgr_hide_list:{slug}:1')],
                [('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')],
            ])
        )

    # ---------------------------------------------------------------------------
    # Phase 5C: provider-scoped Show Product (with Phase 5B confirmation gates)
    # ---------------------------------------------------------------------------

    def _render_catmgr_show_list(
        self, chat_id: int, db, slug: str, page: int = 1, message_id: int | None = None
    ) -> None:
        """List currently hidden products for a provider so admin can pick one to show."""
        prov = db.scalar(select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True)))
        if prov is None:
            self._render_catmgr_providers(chat_id, db, message_id)
            return

        products = list(db.scalars(
            select(Product)
            .where(Product.is_active.is_(True), Product.store_visible.is_(False),
                   Product.provider_id == prov.id)
            .order_by(Product.name)
        ))
        back_btn = [('\u25c0\ufe0f Back', f'admin:catmgr_menu:{slug}')]
        if not products:
            self._send_or_edit(chat_id, message_id,
                               f"\U0001f648 No Hidden Products\n\nAll {prov.name} products are currently visible.",
                               keyboard([back_btn]))
            return

        total_pages = max(1, math.ceil(len(products) / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))
        page_items = products[(page - 1) * ADMIN_PAGE_SIZE: page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            ptype = self._catmgr_product_type(prod)
            icon = self._catmgr_status_icon(prod, ptype)
            rows.append([(f"{icon} {prod.name} \u2014 {price} {prod.currency}",
                           f"admin:catmgr_show_do:{prod.id}:{slug}:{page}", emoji_id)])
        rows.extend(self._build_pagination_rows(
            page, total_pages, f"admin:catmgr_show_list:{slug}", f"admin:catmgr_menu:{slug}"))
        self._send_or_edit(chat_id, message_id,
                           f"\U0001f648 {prov.name} \u2014 Hidden Products\n\nChoose a product to show:",
                           keyboard(rows))

    def _handle_catmgr_show_do(
        self, chat_id: int, db, product_id: int, slug: str, page: int,
        admin_user_id: int, message_id: int | None = None, *, confirmed: bool = False
    ) -> None:
        """Publish (show) a provider-owned product with Phase 5B confirmation gates.

        Gates (identical to _handle_catmgr_publish):
          CDK + available          -> publish directly
          CDK + unavailable        -> confirmation before mutation
          team_invite + available  -> team_invite warning before mutation
          team_invite + unavailable -> combined warning before mutation
        """
        product, prov = self._catmgr_resolve(db, product_id, slug)
        if product is None:
            self._send_or_edit(chat_id, message_id,
                               "\u26a0\ufe0f Product not found or provider mismatch.\n\nThe catalog may have changed.",
                               keyboard([[('\u25c0\ufe0f Back', f'admin:catmgr_show_list:{slug}:{page}'),
                                          ('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')]]))
            return

        if product.store_visible:
            self._send_or_edit(chat_id, message_id,
                               f"\u2139\ufe0f Already visible.\n\n{product.name}",
                               keyboard([[('\u25c0\ufe0f Back', f'admin:catmgr_show_list:{slug}:1'),
                                          ('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')]]))
            return

        ptype = self._catmgr_product_type(product)
        is_team_invite = (ptype == "team_invite")
        is_unavailable = not product.availability

        if not confirmed and (is_team_invite or is_unavailable):
            warnings: list[str] = []
            if is_team_invite:
                warnings.append(
                    "\U0001f465 This is a team-invite product.\n"
                    "Buyers will need to provide additional information (e.g. account ID) "
                    "before checkout can complete."
                )
            if is_unavailable:
                warnings.append(
                    "\u26a0\ufe0f The supplier currently reports this product as unavailable.\n"
                    "Publishing it will not make it purchasable until supplier availability returns."
                )
            warning_text = "\n\n".join(warnings)
            confirm_cb = f"admin:catmgr_show_confirm:{product_id}:{slug}:{page}"
            cancel_cb  = f"admin:catmgr_show_list:{slug}:{page}"
            self._send_or_edit(
                chat_id, message_id,
                f"\u26a0\ufe0f Confirm: Show Product\n\n{product.name}\n\n{warning_text}",
                keyboard([
                    [('\u2705 Publish Anyway', confirm_cb)],
                    [('\u274c Cancel', cancel_cb)],
                ])
            )
            return

        catalog = CatalogService(db, settings=self.settings)
        product, _ = catalog.set_product_visibility(product_id, visible=True,
                                                    admin_telegram_id=admin_user_id)
        note = ""
        if not product.availability:
            note = "\n\n\u26a0\ufe0f Product is currently unavailable from the supplier. Customers cannot purchase it until availability returns."
        self._send_or_edit(
            chat_id, message_id,
            f"\U0001f441 Product Visible\n\n{product.name}\n\nThe product is now allowed to appear in the store.{note}",
            keyboard([
                [('\u25c0\ufe0f Back to Hidden Products', f'admin:catmgr_show_list:{slug}:1')],
                [('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}')],
            ])
        )

    # ---------------------------------------------------------------------------
    # ---------------------------------------------------------------------------
    # Phase 5C: provider-scoped Sync This Catalog
    # ---------------------------------------------------------------------------

    def _handle_catmgr_sync(
        self, chat_id: int, db, slug: str, message_id: int | None = None
    ) -> None:
        """Sync one provider's catalog explicitly by slug.

        IMPORTANT: CatalogService.sync(provider_row=None) defaults to InsightX.
        We ALWAYS pass the explicit provider_row resolved from the slug so that:
          - admin:catmgr_sync:insightx  -> syncs InsightX only
          - admin:catmgr_sync:reseller  -> syncs Reseller API only
        A Reseller-triggered sync can never accidentally trigger an InsightX sync.
        """
        prov = db.scalar(select(Provider).where(Provider.slug == slug, Provider.is_active.is_(True)))
        if prov is None:
            self._render_catmgr_providers(chat_id, db, message_id)
            return

        back_btns = [[('\u25c0\ufe0f Provider Menu', f'admin:catmgr_menu:{slug}'), ('\u25c0\ufe0f Catalogs', 'admin:catmgr')]]
        catalog = CatalogService(db, settings=self.settings)
        try:
            result = catalog.sync(provider_row=prov)  # explicit provider_row — never implicit/default
            fee_label = f"{result.gateway_fee_percent}% (estimated)"
            text = (
                f"\U0001f504 {prov.name} Catalog Sync Complete\n\n"
                f"Products fetched: {result.fetched}\n"
                f"Products updated: {result.updated}\n"
                f"Saleable: {result.saleable}\n"
                f"Unavailable: {result.unavailable}\n\n"
                f"Pricing:\n"
                f"Markup: {result.markup_value}%\n"
                f"Gateway Fee: {fee_label}\n"
                f"Sync completed successfully."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard(back_btns))
        except CatalogSyncLockedError:
            self._send_or_edit(chat_id, message_id,
                               "\u23f3 Catalog sync is already running.\n\nPlease wait for it to finish.",
                               keyboard(back_btns))
        except Exception as exc:
            logger.warning("catmgr_sync_failed slug=%s: %s", slug, exc)
            self._send_or_edit(chat_id, message_id,
                               f"\u274c Sync Failed ({prov.name})\n\nError: {exc}",
                               keyboard(back_btns))

    # ===========================================================================
    # End Phase 5C
    # ===========================================================================

    def _show_deep_link_product(self, chat_id: int, db, product_id: int, user: dict | None = None) -> None:
        lang = self._get_user_lang(db, chat_id, user)
        product = db.get(Product, product_id)
        if not product or not product.store_visible or not product.is_active:
            self._show_store(chat_id, db, user=user)
            return

        miniapp_url = self.settings.get_effective_miniapp_url()
        if miniapp_url:
            separator = "&" if "?" in miniapp_url else "?"
            prod_miniapp_url = f"{miniapp_url}{separator}product_id={product.id}"
            price = resolve_final_price(product)
            text = t_product_deep_link(lang, product.display_name, str(price), product.currency or 'EGP')
            open_btn_text = f"🚀 فتح {product.display_name} في المتجر" if lang == "ar" else f"🚀 Open {product.display_name} in Store"
            buttons = [
                [{"text": open_btn_text, "web_app": {"url": prod_miniapp_url}}],
                [(t_btn("main_menu", lang), "store")],
            ]
            self._send_or_edit(chat_id, None, text, keyboard(buttons))
        else:
            self._show_product(chat_id, db, product)

    def _show_market_miniapp(self, chat_id: int, db, message_id: int | None = None, user: dict | None = None) -> None:
        lang = self._get_user_lang(db, chat_id, user)
        miniapp_url = self.settings.get_effective_miniapp_url()
        if miniapp_url:
            text = t_market_miniapp_text(lang)
            buttons = [
                [{"text": t_btn("open_market_miniapp", lang), "web_app": {"url": miniapp_url}}],
                [(t_btn("browse_store", lang), "store"), (t_btn("my_orders", lang), "orders")],
            ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))
        else:
            self._show_store(chat_id, db, message_id, user=user)

    def _show_store(self, chat_id: int, db, message_id: int | None = None, user: dict | None = None) -> None:
        lang = self._get_user_lang(db, chat_id, user)
        settings = self.settings
        catalog = CatalogService(db, settings=settings)
        categories = catalog.list_categories()

        rows = []
        miniapp_url = settings.get_effective_miniapp_url()
        if miniapp_url:
            rows.append([{"text": t_btn("open_market_miniapp", lang), "web_app": {"url": miniapp_url}}])

        if len(categories) == 1:
            cat = categories[0]
            products = catalog.list_products(cat.id)
            btn_title = f"🛍️ تصفح جميع المنتجات ({len(products)})" if lang == "ar" else f"🛍️ Browse All Products ({len(products)})"
            rows.append([(btn_title, f"cat:{cat.id}")])
        else:
            for category in categories:
                cat_prods = catalog.list_products(category.id)
                rows.append([(f"📂 {category.name} ({len(cat_prods)})", f"cat:{category.id}")])

        rows.append([(t_btn("my_orders", lang), 'orders'), (t_btn("payment_methods", lang), 'payments')])
        rows.append([(t_btn("promotions", lang), 'offers'), (t_btn("giveaways", lang), 'giveaways')])
        rows.append([(t_btn("my_account", lang), 'account'), self._support_button(t_btn("support", lang))])

        text = t_store_header(lang)
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _show_category(
        self,
        chat_id: int,
        db,
        category_id: int,
        message_id: int | None = None,
        page: int = 1,
        force_refresh: bool = False,
    ) -> None:
        category = db.get(Category, category_id)
        products = CatalogService(db, settings=self.settings).list_products(category_id)
        cat_title = f"📂 {category.name}" if category else "🛍️ SubZone Catalog"

        if not products:
            text = f"{cat_title}\n\nNo products are currently available in this category."
            rows = [
                [('🔄 Refresh', f'cat_refresh:{category_id}:1')],
                [('◀️ Main Menu', 'store')],
            ]
            self._send_or_edit(chat_id, message_id, text, keyboard(rows))
            return

        total_products = len(products)
        total_pages = max(1, math.ceil(total_products / CATALOG_PAGE_SIZE))
        current_page = max(1, min(total_pages, int(page)))

        # Phase 3: use EffectiveCapacityService (supplier + financial capacity)
        # to ensure consistent availability across all customer channels.
        #
        # Cache strategy:
        #   force_refresh=True (cat_refresh callback): warm the shared snapshot ONCE
        #   via SupplierCapacityService, then read from the freshened cache.
        #   force_refresh=False (initial render): read from existing cache.
        # This preserves the ONE-batch-per-refresh performance guarantee.
        direct_products = [p for p in products if p.purchase_mode != "SUPPORT_ASSISTED"]
        snapshot = None
        effective_caps = {}
        if direct_products:
            supplier_products = [p for p in direct_products if p.fulfillment_source != "OWN_STOCK"]
            if supplier_products:
                capacity_svc = SupplierCapacityService(db, self.settings)
                snapshot = capacity_svc.get_capacity_snapshot(force_refresh=force_refresh)

            # Own-stock availability is read locally; supplier products reuse the warmed snapshot.
            effective_svc = EffectiveCapacityService(db, self.settings)
            effective_caps = effective_svc.get_effective_capacities(direct_products, live=False)

        # Build a capacities dict compatible with reorder_by_availability.
        # reorder_by_availability uses cap.available_quantity and cap.is_purchasable.
        # EffectiveCapacity uses effective_quantity and is_purchasable — adapt via namedtuple shim.
        from collections import namedtuple
        _CapShim = namedtuple('_CapShim', ['available_quantity', 'is_purchasable'])
        capacities = {
            pid: _CapShim(available_quantity=ec.effective_quantity, is_purchasable=ec.is_purchasable)
            for pid, ec in effective_caps.items()
        }
        support_provider_availability = support_provider_availability_by_product(
            db,
            [p for p in products if p.purchase_mode == "SUPPORT_ASSISTED"],
        )
        for product in products:
            if product.purchase_mode == "SUPPORT_ASSISTED":
                support_available = (
                    product.support_purchase_status == "AVAILABLE"
                    and support_provider_availability.get(product.id, bool(product.availability))
                )
                capacities[product.id] = _CapShim(
                    available_quantity=1 if support_available else 0,
                    is_purchasable=support_available,
                )

        # Apply stable presentation-level availability reordering (available first, mixed order preserved)
        products = reorder_by_availability(products, capacities)

        logger.info(
            "CATEGORY_RENDER",
            extra={
                "fields": {
                    "category_name": category.name if category else "All",
                    "product_count": total_products,
                    "page": current_page,
                    "total_pages": total_pages,
                    "snapshot_obtained": snapshot is not None,
                    "balance_usdt": str(snapshot.balance_usdt) if snapshot else "None",
                    "supplier_product_count": len(snapshot.supplier_products) if snapshot else 0,
                    "force_refresh": force_refresh,
                }
            },
        )

        start_idx = (current_page - 1) * CATALOG_PAGE_SIZE
        end_idx = start_idx + CATALOG_PAGE_SIZE
        page_products = products[start_idx:end_idx]

        rows = []
        for product in page_products:
            price = resolve_final_price(product)
            emoji_id = get_product_custom_emoji_id(product.display_name) or get_product_custom_emoji_id(product.name)
            cap = capacities.get(product.id)
            avail_qty = cap.available_quantity if cap else 0

            if product.purchase_mode == "SUPPORT_ASSISTED":
                support_available = (
                    product.support_purchase_status == "AVAILABLE"
                    and support_provider_availability.get(product.id, bool(product.availability))
                )
                button_text = (
                    f"💬 {product.display_name} — {price} {product.currency}"
                    if support_available
                    else f"❌ {product.display_name} — SOLD OUT"
                )
            elif avail_qty > 0 and product.store_visible and product.is_active and product.availability:
                button_text = f"🟢 ({avail_qty}) {product.display_name} — {price} {product.currency}"
            else:
                button_text = f"❌ {product.display_name} — {price} {product.currency}"

            logger.info(
                "CATEGORY_PRODUCT_BUTTON",
                extra={
                    "fields": {
                        "product_id": product.id,
                        "name": product.name,
                        "display_name": product.display_name,
                        "supplier_product_id": product.supplier_product_id,
                        "cost_usdt": str(eff_detail.supplier_cost_usdt) if (eff_detail := effective_caps.get(product.id)) else None,
                        "stock": eff_detail.supplier_stock if eff_detail else None,
                        "available_quantity": avail_qty,
                        "button_text": button_text,
                    }
                },
            )

            rows.append([(button_text, f"prod:{product.id}:{current_page}", emoji_id)])

        # Pagination & Refresh navigation rows
        if total_pages > 1:
            prev_btn = ('◀️', f'cat_page:{category_id}:{current_page - 1}') if current_page > 1 else (' ', 'noop')
            page_btn = (f'{current_page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'cat_page:{category_id}:{current_page + 1}') if current_page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('🔄 Refresh', f'cat_refresh:{category_id}:{current_page}')])
        rows.append([('◀️ Main Menu', 'store')])

        header_text = (
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"{cat_title}\n\n"
            "Choose a product to purchase:\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        self._send_or_edit(chat_id, message_id, header_text, keyboard(rows))

    def _show_product(
        self,
        chat_id: int,
        db,
        product_id: int,
        message_id: int | None = None,
        quantity: int = 1,
        catalog_page: int = 1,
    ) -> None:
        product = db.get(Product, product_id)
        if product is None or not product.store_visible or not product.is_active:
            raise CheckoutError("This product is currently unavailable")

        # Phase 3: use EffectiveCapacityService for consistent availability with Mini App.
        back_target = f"cat_page:{product.category_id}:{catalog_page}" if product.category_id else "store"

        if product.purchase_mode == "SUPPORT_ASSISTED":
            if not support_purchase_is_available(db, product):
                self._send_or_edit(
                    chat_id,
                    message_id,
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"❌ Product Sold Out\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"{product.display_name} is currently marked sold out. Please check back later.\n"
                    f"━━━━━━━━━━━━━━━━━━━━",
                    keyboard([
                        [('◀️ Back to Catalog', back_target), ('🏠 Store Menu', 'store')],
                    ]),
                )
                return

            max_qty = max(1, self.settings.max_product_quantity)
            qty = max(1, min(max_qty, quantity))
            final_price = resolve_final_price(product)
            duration = f"\n⏱ Duration: {product.duration}" if product.duration else ""
            delivery = f"\n📦 Delivery: Manual by support"
            text = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"✨ {product.display_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💰 Listed price: {final_price} {product.currency}{duration}{delivery}\n"
                "💬 Contact support to confirm availability and final price before payment.\n\n"
                f"🔢 Quantity requested: {qty}\n\n"
                f"📝 Description:\n{product.description or 'Support will confirm the product details.'}\n"
                "━━━━━━━━━━━━━━━━━━━━"
            )
            prev_qty = max(1, qty - 1)
            next_qty = min(max_qty, qty + 1)
            qty_row = [
                ('➖', f'prod_qty:{product.id}:{prev_qty}:{catalog_page}'),
                (f'📦 {qty}', 'noop'),
                ('➕', f'prod_qty:{product.id}:{next_qty}:{catalog_page}'),
            ]
            self._send_or_edit(
                chat_id,
                message_id,
                text,
                keyboard([
                    qty_row,
                    [('💬 Request through Support', f'support_purchase:{product.id}:{qty}')],
                    [('◀️ Back to Catalog', back_target), ('🏠 Store Menu', 'store')],
                ]),
            )
            return

        effective_svc = EffectiveCapacityService(db, self.settings)
        eff_cap = effective_svc.get_effective_capacity(product)
        avail_qty = eff_cap.effective_quantity

        # If available_quantity == 0: show OUT OF STOCK / UNAVAILABLE card with NO checkout button
        if avail_qty <= 0 or not eff_cap.is_purchasable or not product.availability:
            text = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ Product Unavailable\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Product: {product.display_name}\n"
                f"Status:  🔴 OUT OF STOCK\n\n"
                f"This product is currently out of stock or unavailable for instant delivery.\n\n"
                f"Possible reasons:\n"
                f"• Supplier stock is empty\n"
                f"• Current supplier wallet balance cannot cover this product\n\n"
                f"Please check back shortly or explore other available products.\n"
                f"━━━━━━━━━━━━━━━━━━━━"
            )
            self._send_or_edit(
                chat_id,
                message_id,
                text,
                keyboard([
                    [('◀️ Back to Catalog', back_target), ('🏠 Store Menu', 'store')]
                ])
            )
            return

        # Available product UI with live capacity bounding
        max_qty = min(self.settings.max_product_quantity, avail_qty)
        qty = max(1, min(max_qty, quantity))
        final_price = resolve_final_price(product)
        total_price = money(final_price * qty)
        duration = f"\n⏱ Duration: {product.duration}" if product.duration else ""
        delivery = f"\n⚡ Delivery: {product.delivery_type}" if product.delivery_type else "\n⚡ Delivery: Instant Digital Activation"
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"✨ {product.display_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 Unit price: {final_price} {product.currency}{duration}{delivery}\n"
            f"🟢 Available:  {avail_qty} in stock\n\n"
            f"🔢 Quantity:   {qty}\n"
            f"💵 Total:      {total_price} {product.currency}\n\n"
            f"📝 Description:\n{product.description or 'Official digital subscription with instant activation.'}\n"
            f"━━━━━━━━━━━━━━━━━━━━"
        )
        prev_qty = max(1, qty - 1)
        next_qty = min(max_qty, qty + 1)
        qty_row = [
            ('➖', f'prod_qty:{product.id}:{prev_qty}:{catalog_page}'),
            (f'📦 {qty}', 'noop'),
            ('➕', f'prod_qty:{product.id}:{next_qty}:{catalog_page}'),
        ]
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                qty_row,
                [(f'🛒 Continue to Checkout ({qty} × {final_price} = {total_price} {product.currency})', f'buy:{product.id}:{qty}')],
                [('◀️ Back to Catalog', back_target), ('🏠 Store Menu', 'store')]
            ])
        )

    def _choose_wallet(self, chat_id: int, session_id: str, message_id: int | None = None, db: Any = None) -> None:
        close_db = False
        if db is None:
            db = SessionLocal()
            close_db = True
        try:
            session = db.get(CheckoutSession, session_id)
            if not session or session.state != "ACTIVE":
                self._send_or_edit(
                    chat_id,
                    message_id,
                    "⚠️ Checkout session is no longer active.",
                    keyboard([[('🛍️ Store Menu', 'store')]])
                )
                return

            product = db.get(Product, session.product_id)
            qty = session.quantity or 1
            unit_price = resolve_final_price(product) if product else Decimal("0.00")
            subtotal = money(unit_price * qty)
            discount = session.discount_amount or Decimal("0.00")
            total_due = max(Decimal("0.00"), subtotal - discount)
            promocode = db.get(PromoCode, session.promocode_id) if session.promocode_id else None

            prod_name = product.display_name if product else "Digital Product"
            if promocode:
                summary_text = (
                    f"🛒 <b>Checkout Summary</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 Product: <b>{html.escape(prod_name)}</b>\n"
                    f"🔢 Quantity: <b>{qty}</b>\n"
                    f"💵 Subtotal: {subtotal} EGP\n"
                    f"🏷️ Promo Code: <code>{html.escape(promocode.code)}</code> (-{discount} EGP)\n"
                    f"✨ Total to Pay: <b>{total_due} EGP</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"💳 Choose your wallet payment provider:"
                )
                promo_row = [('❌ Remove Promo Code', f'promo_remove:{session_id}')]
            else:
                summary_text = (
                    f"🛒 <b>Checkout Summary</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 Product: <b>{html.escape(prod_name)}</b>\n"
                    f"🔢 Quantity: <b>{qty}</b>\n"
                    f"💵 Total to Pay: <b>{subtotal} EGP</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"💳 Choose your wallet payment provider:"
                )
                promo_row = [('🏷️ Apply Promo Code', f'promo_input:{session_id}')]

            payment_methods = PaymentMethodsSettingsService(db).get_effective(self.settings)
            rows = []
            if payment_methods.sha7nawy_active:
                rows.extend([
                    [('🔴 Vodafone Cash', f'wallet:{session_id}:vf_cash')],
                    [('🟠 Orange Cash', f'wallet:{session_id}:or_cash')],
                    [('🟢 Etisalat Cash', f'wallet:{session_id}:et_cash')],
                ])
            if payment_methods.cryptobot_active:
                try:
                    pricing_svc = PricingSettingsService(db)
                    eff_rate = pricing_svc.get_effective_fx_rate(self.settings)
                except Exception:
                    eff_rate = None

                if product and product.manual_usdt_price:
                    crypto_total = money(product.manual_usdt_price * qty)
                    rows.append([('💎 CryptoBot (USDT) ~' + str(crypto_total) + ' USDT', f'wallet:{session_id}:cryptobot')])
                elif eff_rate and eff_rate > Decimal("0.00"):
                    from decimal import ROUND_CEILING
                    crypto_amt = (total_due / eff_rate).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
                    rows.append([('💎 CryptoBot (USDT) ~' + str(crypto_amt) + ' USDT', f'wallet:{session_id}:cryptobot')])

            rows.append(promo_row)
            rows.append([('◀️ Cancel & Back to Store', 'store')])
            markup = keyboard(rows)
            self._send_or_edit(chat_id, message_id, summary_text, markup)
        finally:
            if close_db:
                db.close()

    def _show_orders(self, chat_id: int, db, telegram_user_id: int, message_id: int | None = None) -> None:
        user = db.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        orders = list(db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc()).limit(20))) if user else []
        if not orders:
            text = "📦 My Orders\n━━━━━━━━━━━━━━━━━━━━\nYou have no orders yet.\n\nBrowse the Store to place your first order!"
            rows = [[('🛍️ Browse Store', 'store')]]
        else:
            text = "📦 My Orders\n━━━━━━━━━━━━━━━━━━━━\nChoose an order to view its status & activation codes:"
            status_emojis = {
                "FULFILLED": "✅",
                "PAYMENT_CONFIRMED": "⏳",
                "FULFILLMENT_PENDING": "⏳",
                "FULFILLMENT_PROCESSING": "⏳",
                "PENDING_PAYMENT": "💳",
                "FAILED": "❌",
                "CANCELLED": "🚫",
            }
            rows = [[(f"{status_emojis.get(order.status, '📦')} {order.internal_order_id} · {order.customer_amount} EGP", f"order:{order.id}")] for order in orders]
            rows.append([('🛍️ Store Menu', 'store')])
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _show_order(self, chat_id: int, db, telegram_user_id: int, order_id: int, message_id: int | None = None) -> None:
        order = db.scalar(select(Order).where(Order.id == order_id, Order.user.has(telegram_user_id=telegram_user_id)))
        if order is None:
            raise CheckoutError("Order not found")
        product = db.get(Product, order.product_id)
        payment_status = order.payment.status.title() if order.payment else "Not created"
        discount_str = f"Discount:   -{order.discount_amount} {order.currency}\n" if order.discount_amount and order.discount_amount > Decimal("0.00") else ""
        text = (
            f"📦 Order {order.internal_order_id}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Product:    {product.display_name if product else 'Digital product'}\n"
            f"Quantity:   {order.quantity}\n"
            f"Unit price: {order.customer_price} {order.currency}\n"
            f"{discount_str}"
            f"Total:      {order.customer_amount} {order.currency}\n"
            f"Payment:    {payment_status}\n"
            f"Status:     {order.status.replace('_', ' ').title()}\n"
            f"Date:       {order.created_at:%Y-%m-%d %H:%M UTC}"
        )
        if order.status == "FULFILLED" and order.delivery_result:
            codes: list[str] = order.delivery_result.get("codes") or []
            raw_instructions: Any = order.delivery_result.get("delivery_instructions")
            delivery_instructions: str | None = str(raw_instructions).strip() if raw_instructions else None
            if not delivery_instructions:
                delivery_instructions = None

            if codes and delivery_instructions:
                formatted = "\n".join(f"  🔑 {sanitize_delivery_code(code)}" for code in codes)
                text += (
                    f"\n\n🎁 Your Activation Code(s):\n{formatted}\n\n"
                    f"📋 Delivery Instructions:\n{delivery_instructions}\n\n"
                    "⚠️ Keep these safe — they cannot be re-issued."
                )
            elif codes:
                formatted = "\n".join(f"  🔑 {sanitize_delivery_code(code)}" for code in codes)
                text += f"\n\n🎁 Your Activation Code(s):\n{formatted}\n\n⚠️ Keep these safe — they cannot be re-issued."
            elif delivery_instructions:
                text += f"\n\n📋 Delivery Instructions:\n{delivery_instructions}\n\n✅ Your product is ready. Contact support if you need help."
            else:
                text += "\n\n✅ Your product is ready. Contact support if you need help."
        elif order.status == "FULFILLMENT_REVIEW":
            text += "\n\n⏳ Your order is being reviewed by our team. We will notify you once ready."
        elif order.status in {"FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"}:
            text += "\n\n⏳ Your product is being prepared. Please wait a moment."

        buttons = []
        if order.status in {OrderStatus.PENDING_PAYMENT.value, OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value}:
            buttons.append([('❌ Cancel Payment', f'cancel_pay:{order.id}')])
        buttons.append([self._support_button('📞 Order Support')])
        buttons.append([('🛍️ Store', 'store'), ('📦 My Orders', 'orders')])
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _show_cancel_payment_confirm(self, chat_id: int, db, telegram_user_id: int, order_id: int, message_id: int | None = None) -> None:
        order = db.scalar(select(Order).where(Order.id == order_id, Order.user.has(telegram_user_id=telegram_user_id)))
        if order is None:
            self._send_or_edit(chat_id, message_id, "⚠️ Order not found.", keyboard([[('🛍️ Store Menu', 'store')]]))
            return
        if order.status in {OrderStatus.PAYMENT_CONFIRMED.value, OrderStatus.FULFILLMENT_PENDING.value, OrderStatus.FULFILLMENT_PROCESSING.value, OrderStatus.FULFILLED.value}:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Payment Already Completed\n\nThis payment has already been confirmed and cannot be cancelled.",
                keyboard([[('📦 View Order Status', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return
        if order.status == OrderStatus.CANCELLED.value:
            self._send_or_edit(
                chat_id,
                message_id,
                "ℹ️ Payment Already Cancelled\n\nThis payment request has already been cancelled.",
                keyboard([[('🛍️ Back to Store', 'store')], [('📦 My Orders', 'orders')]])
            )
            return
        if order.status not in {OrderStatus.PENDING_PAYMENT.value, OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value}:
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ This order cannot be cancelled in its current state ({order.status}).",
                keyboard([[('📦 View Order Status', f'order:{order.id}')], [('🛍️ Store Menu', 'store')]])
            )
            return

        text = (
            f"⚠️ Cancel Payment?\n\n"
            f"Order:\n"
            f"{order.internal_order_id}\n\n"
            f"Amount:\n"
            f"{order.customer_amount} {order.currency}\n\n"
            f"This cancels the order in SubZone. A transfer you already approved or sent may still complete. "
            f"If money was deducted, contact support.\n\n"
            f"Are you sure you want to cancel this payment request?"
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                [('✅ Yes, Cancel Payment', f'cancel_pay_confirm:{order.id}'), ('↩️ Keep Payment', f'order:{order.id}')]
            ])
        )

    def _handle_cancel_payment_confirm(self, chat_id: int, db, telegram_user_id: int, order_id: int, message_id: int | None = None) -> None:
        service = OrderService(db, self.settings)
        try:
            order, msg = service.cancel_payment_request(order_id, telegram_user_id)
        except ValueError as exc:
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ {exc}",
                keyboard([[('📦 View Order Status', f'order:{order_id}')], [('🛍️ Store Menu', 'store')]])
            )
            return

        text = (
            f"❌ Payment Cancelled\n\n"
            f"Order:\n"
            f"{order.internal_order_id}\n\n"
            f"The payment request has been cancelled.\n\n"
            f"This only cancels the order in SubZone. A transfer you already approved or sent may still complete. "
            f"If money was deducted, contact support so we can review it."
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                [('🛍️ Back to Store', 'store'), ('📦 My Orders', 'orders')]
            ])
        )

    def _show_payments(self, chat_id: int, message_id: int | None = None) -> None:
        text = (
            "💳 Payment Methods\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "SubZone supports automated wallet payments via:\n\n"
            "• 🔴 Vodafone Cash\n"
            "• 🟠 Orange Cash\n"
            "• 🟢 Etisalat Cash\n\n"
            "How to order:\n"
            "1. Choose any product in the Store & tap 'Buy Now'.\n"
            "2. Select your wallet network & enter your 11-digit mobile number.\n"
            "3. Approve the payment request on your phone.\n"
            "4. Your activation codes are delivered instantly in Telegram!"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard([[('🛍️ Browse Store', 'store'), ('📦 My Orders', 'orders')]]))

    def _show_wallet(self, chat_id: int, db, user: Any, message_id: int | None = None) -> None:
        """Display customer SubZone Wallet summary and deep link to Mini App."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        telegram_uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        account = db.scalar(select(User).where(User.telegram_user_id == telegram_uid)) if telegram_uid else None
        wallet = None
        if account:
            wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == account.id, UserWallet.currency == "EGP"))

        balance_str = f"{wallet.balance:.2f}" if wallet else "0.00"
        locked_str = f"{wallet.locked_balance:.2f}" if wallet else "0.00"

        text = t_wallet_dashboard(lang, balance_str, locked_str)

        miniapp_base = self.settings.get_effective_miniapp_url()
        buttons: list[list[Any]] = []
        if miniapp_base:
            buttons.append([{"text": t_btn("open_wallet", lang), "web_app": {"url": f"{miniapp_base}/wallet"}}])
        buttons.append([(t_btn("deposit_funds", lang), "wallet:deposit")])
        buttons.append([(t_btn("store_menu", lang), "store"), (t_btn("my_orders", lang), "orders")])
        lucky_tickets_btn = "🎟️ تذاكر الحظ" if lang == "ar" else "🎟️ Lucky Tickets"
        buttons.append([(lucky_tickets_btn, "tickets"), self._support_button(t_btn("support", lang))])

        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_wallet_deposit_init(self, chat_id: int, db: Any, user: Any, message_id: int | None = None) -> None:
        """Present deposit amount options (presets and custom)."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        text = t_deposit_init(lang)
        buttons = [
            [("50 EGP", "wallet:dep_amt:50"), ("100 EGP", "wallet:dep_amt:100")],
            [("250 EGP", "wallet:dep_amt:250"), ("500 EGP", "wallet:dep_amt:500")],
            [(t_btn("custom_amount", lang), "wallet:dep_amt:custom")],
            [(t_btn("cancel", lang), "wallet")],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_wallet_deposit_amount(self, chat_id: int, db: Any, user: Any, amt_str: str, message_id: int | None = None) -> None:
        """Handle preset selection or prompt for custom amount."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        if amt_str == "custom":
            if uid:
                self._user_states[uid] = {"action": "awaiting_deposit_amount", "created_at": time.time()}
            text = t_deposit_amount_prompt(lang)
            self._send_or_edit(chat_id, message_id, text, keyboard([[(t_btn("cancel", lang), "wallet")]]))
            return

        try:
            amt = Decimal(amt_str)
        except Exception:
            self._handle_wallet_deposit_init(chat_id, db, user, message_id)
            return

        self._show_deposit_method_picker(chat_id, amt, message_id, uid=uid, user=user)

    def _show_deposit_method_picker(self, chat_id: int, amount: Decimal, message_id: int | None = None, uid: int | None = None, user: Any = None, db: Any = None) -> None:
        """Show payment gateway wallet network options."""
        lang = self._get_user_lang(None, chat_id, user if isinstance(user, dict) else None)
        close_db = db is None
        session_db = db or SessionLocal()
        if uid:
            self._user_states[uid] = {
                "action": "awaiting_deposit_method",
                "amount": amount,
                "created_at": time.time(),
            }
        text = t_deposit_method_prompt(lang, float(amount))
        try:
            payment_methods = PaymentMethodsSettingsService(session_db).get_effective(self.settings)
            buttons = []
            if payment_methods.sha7nawy_active:
                buttons.extend([
                    [(t_btn("vf_cash", lang), f"wallet:dep_method:vf_cash:{amount}")],
                    [(t_btn("or_cash", lang), f"wallet:dep_method:or_cash:{amount}")],
                    [(t_btn("et_cash", lang), f"wallet:dep_method:et_cash:{amount}")],
                ])

            if payment_methods.cryptobot_active:
                try:
                    pricing_svc = PricingSettingsService(session_db)
                    eff_rate = pricing_svc.get_effective_fx_rate(self.settings)
                    if eff_rate and eff_rate > Decimal("0.00"):
                        from decimal import ROUND_CEILING
                        crypto_amt = (amount / eff_rate).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
                        btn_text = f"💎 CryptoBot (USDT) ~{crypto_amt} USDT" if lang != "ar" else f"💎 كريبتوبوت (USDT) ~{crypto_amt} USDT"
                        buttons.append([(btn_text, f"wallet:dep_method:cryptobot:{amount}")])
                except Exception:
                    pass

            buttons.append([(t_btn("cancel", lang), "wallet")])
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))
        finally:
            if close_db:
                session_db.close()

    def _handle_wallet_deposit_method(self, chat_id: int, db: Any, user: Any, data_val: str, message_id: int | None = None) -> None:
        """Save method and prompt for 11-digit phone number, or create CryptoBot invoice directly."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        parts = data_val.split(":")
        method = parts[0]
        amt_val = Decimal(parts[1]) if len(parts) > 1 else Decimal("50.00")
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)

        if method == "cryptobot":
            if not PaymentMethodsSettingsService(db).is_enabled("cryptobot", self.settings):
                self.client.send_message(
                    chat_id,
                    "⚠️ CryptoBot deposits are currently disabled.",
                    keyboard([[('◀️ Cancel', 'wallet')]])
                )
                return
            import uuid
            from .services.deposit_service import DepositService
            from .providers.cryptobot import CryptoBotProvider

            account = db.scalar(select(User).where(User.telegram_user_id == uid)) if uid else None
            if not account:
                self.client.send_message(chat_id, "⚠️ User account not found.")
                return

            provider = CryptoBotProvider(self.settings)
            notifications = NotificationService(db, self.client)
            svc = DepositService(db, self.settings, notifications)
            try:
                idempotency_key = f"tg-dep-{uuid.uuid4().hex[:16]}"
                deposit, pay_url = svc.create_deposit_request(
                    customer_id=account.id,
                    amount=amt_val,
                    wallet_method="cryptobot",
                    wallet_number="",
                    client_idempotency_key=idempotency_key,
                    provider=provider,
                )

                pay_btn = {"text": "💎 Pay with CryptoBot", "url": pay_url} if pay_url else ("🔄 Refresh", f"wallet:dep_refresh:{deposit.id}")
                if lang == "ar":
                    resp_text = (
                        "💎 <b>تم إنشاء طلب إيداع الرصيد عبر CryptoBot!</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"💰 <b>المبلغ بالجنيه:</b> <code>{deposit.amount:.2f} EGP</code>\n"
                        f"💎 <b>المبلغ المطلوب:</b> <code>{deposit.crypto_amount} {deposit.crypto_currency}</code>\n"
                        f"🆔 <b>رقم العملية:</b> <code>{deposit.internal_deposit_id}</code>\n\n"
                        "⚡ <b>الخطوة التالية:</b>\n"
                        "اضغط على الزر أدناه لإتمام الدفع عبر بوت CryptoBot في تيليجرام.\n\n"
                        "<i>فور تأكيد الدفع، سيتم إضافة الرصيد إلى محفظتك فوراً وتلقائياً!</i>"
                    )
                    buttons = [
                        [pay_btn],
                        [("🔄 التحقق من حالة الإيداع", f"wallet:dep_refresh:{deposit.id}")],
                        [(t_btn("wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")],
                    ]
                else:
                    resp_text = (
                        "💎 <b>CryptoBot Deposit Invoice Created!</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"💰 <b>Amount (EGP):</b> <code>{deposit.amount:.2f} EGP</code>\n"
                        f"💎 <b>Crypto Due:</b> <code>{deposit.crypto_amount} {deposit.crypto_currency}</code>\n"
                        f"🆔 <b>Deposit ID:</b> <code>{deposit.internal_deposit_id}</code>\n\n"
                        "⚡ <b>Next Step:</b>\n"
                        "Click the button below to pay via CryptoBot in Telegram.\n\n"
                        "<i>Your EGP wallet balance will be credited automatically upon payment confirmation!</i>"
                    )
                    buttons = [
                        [pay_btn],
                        [("🔄 Check Deposit Status", f"wallet:dep_refresh:{deposit.id}")],
                        [(t_btn("wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")],
                    ]
                self._send_or_edit(chat_id, message_id, resp_text, keyboard(buttons))
            except Exception as exc:
                self._send_or_edit(
                    chat_id,
                    message_id,
                    f"⚠️ {exc}",
                    keyboard([[(t_btn("wallet", lang), "wallet")]])
                )
            return

        if not PaymentMethodsSettingsService(db).is_enabled(method, self.settings):
            self.client.send_message(
                chat_id,
                "⚠️ Sha7nawy deposits are currently disabled.",
                keyboard([[('◀️ Cancel', 'wallet')]])
            )
            return

        if uid:
            self._user_states[uid] = {
                "action": "awaiting_deposit_wallet_number",
                "amount": amt_val,
                "method": method,
                "created_at": time.time(),
            }
        w_name = t_btn(method, lang)
        text = t_deposit_phone_prompt(lang, w_name, float(amt_val))
        self._send_or_edit(chat_id, message_id, text, keyboard([[(t_btn("cancel", lang), "wallet")]]))

    def _handle_deposit_amount_text(self, db: Any, chat_id: int, user: Any, text: str) -> None:
        """Handle typed custom amount."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        clean_str = text.strip().replace(",", ".")
        try:
            amt = Decimal(clean_str)
            if amt < Decimal("5.00") or amt > Decimal("10000.00"):
                raise ValueError("Outside bounds")
        except Exception:
            self.client.send_message(
                chat_id,
                t_deposit_invalid_amount(lang),
                keyboard([[(t_btn("cancel", lang), "wallet")]]),
            )
            return

        self._show_deposit_method_picker(chat_id, amt, uid=uid, user=user)

    def _handle_deposit_phone_text(self, db: Any, chat_id: int, user: Any, text: str, st: dict[str, Any]) -> None:
        """Process phone number entry and initiate deposit payment."""
        import uuid
        import re
        from .services.deposit_service import DepositService
        from .providers.payment_gateway import Sha7nawyPaymentProvider

        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        clean_phone = re.sub(r"\D", "", text.strip())
        if len(clean_phone) != 11 or not clean_phone.startswith("01"):
            self.client.send_message(
                chat_id,
                t_deposit_invalid_phone(lang),
                keyboard([[(t_btn("cancel", lang), "wallet")]]),
            )
            return

        self._user_states.pop(uid, None)
        account = db.scalar(select(User).where(User.telegram_user_id == uid)) if uid else None
        if not account:
            self.client.send_message(chat_id, "⚠️ حساب المستخدم غير موجود. يرجى البدء بـ /start" if lang == "ar" else "⚠️ User account not found. Please start with /start")
            return

        amount = st.get("amount", Decimal("50.00"))
        method = st.get("method", "vf_cash")
        w_label = t_btn(method, lang)

        provider = Sha7nawyPaymentProvider(self.settings)
        notifications = NotificationService(db, self.client)
        svc = DepositService(db, self.settings, notifications)

        try:
            idempotency_key = f"tg-dep-{uuid.uuid4().hex[:16]}"
            deposit, message = svc.create_deposit_request(
                customer_id=account.id,
                amount=amount,
                wallet_method=method,
                wallet_number=clean_phone,
                client_idempotency_key=idempotency_key,
                provider=provider,
            )

            if lang == "ar":
                resp_text = (
                    "📱 <b>تم إنشاء طلب إيداع الرصيد بنجاح!</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰 <b>المبلغ:</b> <code>{deposit.amount:.2f} EGP</code>\n"
                    f"💳 <b>الشبكة:</b> {w_label}\n"
                    f"📱 <b>رقم المحفظة:</b> <code>{clean_phone}</code>\n"
                    f"🆔 <b>رقم العملية:</b> <code>{deposit.internal_deposit_id}</code>\n\n"
                    "⚡ <b>الخطوة التالية:</b>\n"
                    "ستصلك رسالة أو إشعار تأكيد على هاتفك من شبكة محفظتك. يرجى إدخال الرقم السري لتأكيد عملية التحويل.\n\n"
                    "<i>فور تأكيدك، سيتم إضافة الرصيد إلى محفظتك تلقائياً!</i>"
                )
                buttons = [
                    [("🔄 التحقق من حالة الإيداع", f"wallet:dep_refresh:{deposit.id}")],
                    [(t_btn("wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")],
                ]
            else:
                resp_text = (
                    "📱 <b>Deposit Request Created Successfully!</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰 <b>Amount:</b> <code>{deposit.amount:.2f} EGP</code>\n"
                    f"💳 <b>Provider:</b> {w_label}\n"
                    f"📱 <b>Wallet Number:</b> <code>{clean_phone}</code>\n"
                    f"🆔 <b>Deposit ID:</b> <code>{deposit.internal_deposit_id}</code>\n\n"
                    "⚡ <b>Next Step:</b>\n"
                    "You will receive a confirmation prompt on your phone from your wallet provider. Please enter your PIN to authorize the payment.\n\n"
                    "<i>Once confirmed, your balance will be credited automatically!</i>"
                )
                buttons = [
                    [("🔄 Check Status", f"wallet:dep_refresh:{deposit.id}")],
                    [(t_btn("wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")],
                ]
            self.client.send_message(chat_id, resp_text, keyboard(buttons))
        except Exception as exc:
            from .providers.base import ProviderError
            from .services.deposit_service import (
                DepositCooldownError,
                InvalidDepositAmountError,
                InvalidDepositMethodError,
                InvalidDepositPhoneError,
                DepositConcurrentError,
                DepositStateError,
            )
            # M5: Classify the failure for clear user messaging.
            _is_temporary_gateway = False
            _is_business_rejection = False
            if isinstance(exc, ProviderError):
                sc = getattr(exc, "status_code", None)
                if sc is None or sc >= 500:
                    _is_temporary_gateway = True
                elif 400 <= sc < 500:
                    _is_business_rejection = True

            if _is_temporary_gateway:
                logger.warning(
                    "deposit_gateway_temporary_outage: customer=%s provider=%s exc_type=%s exc=%s",
                    account.id if account else "?",
                    "Sha7nawy",
                    type(exc).__name__,
                    str(exc)[:200],
                    exc_info=True,
                )
                if lang == "ar":
                    error_text = (
                        "⚠️ <b>بوابة الدفع غير متاحة مؤقتاً</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        "نظام الدفع يواجه عطلاً مؤقتاً. يرجى المحاولة مرة أخرى خلال دقيقتين.\n\n"
                        "✅ رصيدك آمن ولم يتأثر."
                    )
                else:
                    error_text = (
                        "⚠️ <b>Payment Gateway Temporarily Unavailable</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        "The payment gateway is temporarily unavailable. Please try again in 2 minutes.\n\n"
                        "✅ Your wallet balance is safe and unaffected."
                    )
            elif isinstance(exc, DepositCooldownError):
                logger.warning(
                    "deposit_cooldown: customer=%s exc=%s",
                    account.id if account else "?",
                    str(exc)[:200],
                )
                secs = getattr(exc, "retry_after_seconds", 60) or 60
                if lang == "ar":
                    error_text = f"⏳ يرجى الانتظار {secs} ثانية قبل إنشاء طلب إيداع جديد."
                else:
                    error_text = f"⏳ Please wait {secs} seconds before creating another deposit request."
            elif isinstance(exc, DepositConcurrentError):
                if lang == "ar":
                    error_text = "❌ لديك طلب إيداع قيد الانتظار حالياً. يرجى الانتظار حتى اكتماله أو إلغاؤه قبل إنشاء طلب جديد."
                else:
                    error_text = "❌ You already have a pending deposit in progress. Please wait for it to complete or cancel it before creating a new one."
            elif isinstance(exc, (InvalidDepositAmountError, InvalidDepositMethodError,
                                  InvalidDepositPhoneError, DepositStateError)):
                logger.info(
                    "deposit_validation_rejected: customer=%s exc_type=%s exc=%s",
                    account.id if account else "?",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                error_text = f"❌ {str(exc)}"
            else:
                logger.warning(
                    "deposit_creation_unexpected_error: customer=%s exc_type=%s exc=%s",
                    account.id if account else "?",
                    type(exc).__name__,
                    str(exc)[:200],
                    exc_info=True,
                )
                if lang == "ar":
                    error_text = (
                        "❌ تعذر إنشاء طلب الإيداع حالياً. يرجى المحاولة لاحقاً أو التواصل مع الدعم."
                    )
                else:
                    error_text = (
                        "❌ Unable to create deposit request at this time. Please try again later or contact Support."
                    )
            self.client.send_message(
                chat_id,
                error_text,
                keyboard([[
                    (t_btn("wallet", lang), "wallet"),
                    self._support_button(t_btn("support", lang)),
                ]]),
            )

    def _handle_wallet_deposit_refresh(self, chat_id: int, db: Any, user: Any, deposit_id: int, message_id: int | None = None) -> None:
        """Check status of deposit with payment gateway."""
        from .services.deposit_service import DepositService
        from .providers.payment_gateway import Sha7nawyPaymentProvider

        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        account = db.scalar(select(User).where(User.telegram_user_id == uid)) if uid else None
        if not account:
            return

        provider = Sha7nawyPaymentProvider(self.settings)
        notifications = NotificationService(db, self.client)
        svc = DepositService(db, self.settings, notifications)

        try:
            deposit, msg = svc.refresh_deposit_status(deposit_id, account.id, provider)
            if deposit.status == "COMPLETED":
                text = t_deposit_confirmed(lang, float(deposit.amount))
                buttons = [[(t_btn("open_wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")]]
            elif deposit.status in {"FAILED", "CANCELLED"}:
                if lang == "ar":
                    text = (
                        f"❌ <b>حالة العملية: {deposit.status}</b>\n\n"
                        f"المبلغ: {deposit.amount:.2f} EGP\n"
                        f"السبب: {deposit.failure_reason or 'لم يتم إتمام العملية'}"
                    )
                    buttons = [[("➕ محاولة إيداع جديدة", "wallet:deposit"), (t_btn("wallet", lang), "wallet")]]
                else:
                    text = (
                        f"❌ <b>Operation Status: {deposit.status}</b>\n\n"
                        f"Amount: {deposit.amount:.2f} EGP\n"
                        f"Reason: {deposit.failure_reason or 'Operation was not completed'}"
                    )
                    buttons = [[("➕ Try Again", "wallet:deposit"), (t_btn("wallet", lang), "wallet")]]
            else:
                if lang == "ar":
                    text = (
                        "⏳ <b>الطلب لا يزال قيد الانتظار</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"المبلغ: <b>{deposit.amount:.2f} EGP</b>\n\n"
                        "يرجى التأكد من قبول الطلب وإدخال الرقم السري على هاتفك المحمول."
                    )
                    buttons = [
                        [("🔄 إعادة التحقق", f"wallet:dep_refresh:{deposit.id}")],
                        [("❌ إلغاء الطلب", f"wallet:dep_cancel:{deposit.id}")],
                        [(t_btn("wallet", lang), "wallet")],
                    ]
                else:
                    text = (
                        "⏳ <b>Deposit is still pending</b>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"Amount: <b>{deposit.amount:.2f} EGP</b>\n\n"
                        "Please approve the prompt and enter your PIN on your mobile phone."
                    )
                    buttons = [
                        [("🔄 Refresh", f"wallet:dep_refresh:{deposit.id}")],
                        [("❌ Cancel Request", f"wallet:dep_cancel:{deposit.id}")],
                        [(t_btn("wallet", lang), "wallet")],
                    ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))
        except Exception as exc:
            err_msg = f"⚠️ تعذر تحديث الحالة حالياً: {exc}" if lang == "ar" else f"⚠️ Unable to update status right now: {exc}"
            self.client.send_message(chat_id, err_msg)

    def _handle_wallet_deposit_cancel(self, chat_id: int, db: Any, user: Any, deposit_id: int, message_id: int | None = None) -> None:
        """Cancel a pending deposit."""
        from .services.deposit_service import DepositService

        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        account = db.scalar(select(User).where(User.telegram_user_id == uid)) if uid else None
        if not account:
            return

        svc = DepositService(db, self.settings)
        try:
            deposit = svc.cancel_deposit(deposit_id, account.id)
            text = t_deposit_cancelled(lang, deposit.internal_deposit_id)
            buttons = [[(t_btn("wallet", lang), "wallet")]]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))
        except Exception as exc:
            err_msg = f"⚠️ تعذر إلغاء الطلب: {exc}" if lang == "ar" else f"⚠️ Unable to cancel request: {exc}"
            self.client.send_message(chat_id, err_msg)

    def _show_tickets(self, chat_id: int, db, user: Any, message_id: int | None = None) -> None:
        """Display customer Lucky Tickets summary and deep link to Mini App."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        telegram_uid = user.telegram_user_id if hasattr(user, "telegram_user_id") else (user.get("id") if isinstance(user, dict) else None)
        account = db.scalar(select(User).where(User.telegram_user_id == telegram_uid)) if telegram_uid else None
        ticket_record = None
        if account:
            ticket_record = db.scalar(select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == account.id))

        available_tickets = ticket_record.available_tickets if ticket_record else 0

        text = t_tickets_screen(lang, available_tickets)

        miniapp_base = self.settings.get_effective_miniapp_url()
        buttons: list[list[Any]] = []
        if miniapp_base:
            btn_hub = "🎟️ تذاكر الحظ وسجل الحركات 🚀" if lang == "ar" else "🎟️ Tickets Hub 🚀"
            btn_arena = "🎡 ساحة سحوبات الحظ 🎪" if lang == "ar" else "🎡 SubZone Luck Arena 🎪"
            buttons.append([{"text": btn_hub, "web_app": {"url": f"{miniapp_base}/tickets"}}])
            buttons.append([{"text": btn_arena, "web_app": {"url": f"{miniapp_base}/luck"}}])
        else:
            arena_label = "🎡 ساحة الحظ" if lang == "ar" else "🎡 Luck Arena"
            buttons.append([(arena_label, "luck")])
        buttons.append([(t_btn("wallet", lang), "wallet"), (t_btn("store_menu", lang), "store")])

        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _show_luck(self, chat_id: int, db, user: Any, message_id: int | None = None) -> None:
        """Display Luck Arena entry and deep link to Mini App."""
        lang = self._get_user_lang(db, chat_id, user if isinstance(user, dict) else None)
        text = t_luck_arena_screen(lang)

        miniapp_base = self.settings.get_effective_miniapp_url()
        buttons: list[list[Any]] = []
        if miniapp_base:
            arena_enter = "🎡 دخول ساحة الحظ 🚀" if lang == "ar" else "🎡 Enter Luck Arena 🚀"
            buttons.append([{"text": arena_enter, "web_app": {"url": f"{miniapp_base}/luck"}}])
        tickets_btn = "🎟️ رصيد تذاكري" if lang == "ar" else "🎟️ My Tickets"
        buttons.append([(tickets_btn, "tickets"), (t_btn("wallet", lang), "wallet")])
        buttons.append([(t_btn("store_menu", lang), "store")])

        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _show_offers(self, chat_id: int, message_id: int | None = None, db: Any = None) -> None:
        should_close = False
        if db is None:
            db = self.db_factory()
            should_close = (self.db_factory is SessionLocal)
        try:
            text = PromotionsService(db).get_text()
        finally:
            if should_close:
                db.close()
        self._send_or_edit(chat_id, message_id, text, keyboard([[('🛍️ View Catalog', 'store'), ('🏠 Main Menu', 'store')]]))

    def _show_giveaways(self, chat_id: int, db: Any = None, message_id: int | None = None) -> None:
        should_close = False
        if db is None:
            db = self.db_factory()
            should_close = (self.db_factory is SessionLocal)
        try:
            gw_svc = GiveawayService(db, self.settings)
            active_giveaways = gw_svc.get_active_giveaways()

            if not active_giveaways:
                text = (
                    "🎁 No active giveaways right now.\n\n"
                    "Check back later! 🍀"
                )
                self._send_or_edit(
                    chat_id,
                    message_id,
                    text,
                    keyboard([
                        [('🎟️ Redeem Promo Code', 'promo_redeem_prompt')],
                        [('◀️ Back to Store', 'store')]
                    ])
                )
                return

            text_parts = [
                "🎁 <b>Active Giveaways</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
            ]
            rows: list[list[Any]] = []

            for gw in active_giveaways:
                prob = (gw.winner_count / gw.ticket_count) * 100 if gw.ticket_count > 0 else 0
                prob_str = f"{prob:g}"
                gw_name_safe = html.escape(gw.name)
                text_parts.append(
                    f"🎁 <b>{gw_name_safe}</b>\n\n"
                    f"🏆 {gw.winner_count} Winner{'s' if gw.winner_count > 1 else ''}\n"
                    f"🎟 {gw.ticket_count} Numbers\n"
                    f"🎯 {prob_str}% Chance to Win\n"
                )
                # Button labels are not HTML-parsed by Telegram — use raw name
                rows.append([(f"🎁 Participate — {gw.name}", f"giveaway:{gw.id}")])

            rows.append([('🎟️ Redeem Promo Code', 'promo_redeem_prompt')])
            rows.append([('◀️ Back to Store', 'store')])
            self._send_or_edit(chat_id, message_id, "\n".join(text_parts), keyboard(rows))
        finally:
            if should_close:
                db.close()

    def _show_giveaway_detail(
        self,
        chat_id: int,
        db: Any,
        user: dict,
        giveaway_id: int,
        message_id: int | None = None,
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        gw = gw_svc.get_giveaway(giveaway_id)
        if gw is None or gw.status != "ACTIVE":
            self._send_or_edit(
                chat_id,
                message_id,
                "🎁 <b>This Giveaway has ended.</b>\n\nAll prizes have already been claimed or the Giveaway is no longer accepting entries.",
                keyboard([[('🎁 Back to Giveaways', 'giveaways')]])
            )
            return

        db_user = db.scalar(select(User).where(User.telegram_user_id == user["id"]))
        if db_user:
            participant = gw_svc.get_user_participation(gw.id, db_user.id)
            if participant:
                if participant.is_winner:
                    if gw.winner_message and not gw.product_id:
                        msg_safe = html.escape(gw.winner_message)
                        self._send_or_edit(
                            chat_id,
                            message_id,
                            f"🏆 <b>You already won this Giveaway!</b>\n\n"
                            f"🎁 <b>{html.escape(gw.name)}</b>\n\n"
                            f"🏆 <b>Your Winner Message & Prize Details:</b>\n"
                            f"{msg_safe}",
                            keyboard([
                                [('🎁 Back to Giveaways', 'giveaways')],
                                [('🛍️ Store', 'store')],
                            ])
                        )
                    else:
                        prod_name_safe = html.escape(gw.product.name if gw.product else gw.name)
                        self._send_or_edit(
                            chat_id,
                            message_id,
                            f"🏆 <b>You already won this Giveaway!</b>\n\n"
                            f"🎁 <b>{prod_name_safe}</b>\n\n"
                            f"📦 Your prize is secured in your orders.",
                            keyboard([
                                [('📦 My Orders', 'orders')],
                                [('🎁 Back to Giveaways', 'giveaways')],
                            ])
                        )
                    return

                rem_free, rem_bonus = gw_svc.get_remaining_cooldowns(gw.id, db_user.id)
                from .services.referral_service import ReferralService
                ref_svc = ReferralService(db, self.settings)
                avail_chances = ref_svc.get_available_giveaway_chances_count(db_user.id, gw.id)

                if rem_free > 0:
                    if avail_chances == 0:
                        rem_mins = math.ceil(rem_free / 60)
                        time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
                        text = (
                            "⏱ <b>You're on cooldown.</b>\n\n"
                            f"You can try again in:\n<b>{time_str}</b>"
                        )
                        self._send_or_edit(
                            chat_id,
                            message_id,
                            text,
                            keyboard([[('🎁 Back to Giveaways', 'giveaways')]])
                        )
                        return
                    elif rem_bonus > 0:
                        rem_mins = math.ceil(rem_bonus / 60)
                        time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
                        text = (
                            "⏱ <b>Bonus ticket cooldown active.</b>\n\n"
                            f"You can use your next bonus ticket in:\n<b>{time_str}</b>"
                        )
                        self._send_or_edit(
                            chat_id,
                            message_id,
                            text,
                            keyboard([[('🎁 Back to Giveaways', 'giveaways')]])
                        )
                        return

        prob = (gw.winner_count / gw.ticket_count) * 100 if gw.ticket_count > 0 else 0
        prob_str = f"{prob:g}"

        gw_name_safe = html.escape(gw.name)
        desc_block = f"{html.escape(gw.description)}\n\n" if gw.description else ""
        text = (
            f"🎁 <b>{gw_name_safe}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"{desc_block}"
            f"🏆 Winners: <b>{gw.winner_count}</b>\n"
            f"🎟 Numbers: <b>{gw.ticket_count}</b>\n"
            f"🎯 Chance to Win: <b>{prob_str}%</b>\n\n"
            "Choose your lucky number:"
        )

        ticket_rows: list[list[Any]] = []
        row: list[Any] = []
        cols_per_row = 4 if gw.ticket_count <= 20 else 5

        for num in range(1, gw.ticket_count + 1):
            btn_text = f"{num:02d}"
            row.append((btn_text, f"giveaway:pick:{gw.id}:{num}"))
            if len(row) == cols_per_row:
                ticket_rows.append(row)
                row = []
        if row:
            ticket_rows.append(row)

        ticket_rows.append([('🎟️ Redeem Promo Code', 'promo_redeem_prompt')])
        ticket_rows.append([('◀️ Back to Giveaways', 'giveaways')])
        self._send_or_edit(chat_id, message_id, text, keyboard(ticket_rows))

    def _handle_giveaway_ticket_pick(
        self,
        chat_id: int,
        db: Any,
        user: dict,
        giveaway_id: int,
        ticket_number: int,
        message_id: int | None = None,
    ) -> None:
        db_user = db.scalar(select(User).where(User.telegram_user_id == user["id"]))
        if db_user is None:
            db_user = OrderService(db, self.settings).upsert_user(
                user["id"], user.get("username"), user.get("first_name"), user.get("last_name"), user.get("language_code")
            )

        gw_svc = GiveawayService(db, self.settings)
        gw = gw_svc.get_giveaway(giveaway_id)
        result = gw_svc.process_ticket_attempt(giveaway_id, db_user.id, ticket_number)

        if result.type == AttemptResultType.WIN:
            if gw and gw.winner_message and not gw.product_id:
                msg_safe = html.escape(gw.winner_message)
                text = (
                    "🎉 <b>CONGRATULATIONS!</b> 🎉\n\n"
                    "You won!\n\n"
                    f"🎁 <b>{html.escape(gw.name)}</b>\n"
                    f"🎟 Winning Number: <b>#{ticket_number:02d}</b>\n\n"
                    f"🏆 <b>Winner Message & Prize Details:</b>\n"
                    f"{msg_safe}\n\n"
                    "✅ Prize delivered successfully!"
                )
                buttons = [
                    [('🎁 Back to Giveaways', 'giveaways')],
                    [('🛍️ Store', 'store')],
                ]
            else:
                prod_name_safe = html.escape(gw.product.name if gw and gw.product else (gw.name if gw else "Prize"))
                text = (
                    "🎉 <b>CONGRATULATIONS!</b> 🎉\n\n"
                    "You won!\n\n"
                    f"🎁 <b>{prod_name_safe}</b>\n"
                    f"🎟 Winning Number: <b>#{ticket_number:02d}</b>\n\n"
                    "✅ Prize secured!\n"
                    "Your subscription is being delivered."
                )
                buttons = [
                    [('📦 My Orders', 'orders')],
                    [('🎁 Back to Giveaways', 'giveaways')],
                ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

            # Dispatch background mass broadcast to all bot users
            self._dispatch_giveaway_winner_broadcast(giveaway_id, db_user.id, ticket_number)

        elif result.type == AttemptResultType.LOSS:
            from .services.referral_service import ReferralService
            ref_svc = ReferralService(db, self.settings)
            rem_chances = ref_svc.get_available_giveaway_chances_count(db_user.id, giveaway_id)
            if rem_chances > 0:
                text = (
                    "😔 <b>Hard Luck!</b>\n\n"
                    f"You picked <b>#{ticket_number:02d}</b>.\n\n"
                    f"#{ticket_number:02d} wasn't a winning number.\n\n"
                    f"🎟 You have <b>{rem_chances} free chance{'s' if rem_chances > 1 else ''}</b> remaining!\n"
                    "Tap below to pick another number immediately:"
                )
                buttons = [
                    [(f"🎟 Pick Again ({rem_chances} left)", f"giveaway:{giveaway_id}")],
                    [('🎁 Back to Giveaways', 'giveaways')]
                ]
            else:
                cd_mins = math.ceil((getattr(gw, "cooldown_seconds", 3600) or 3600) / 60)
                cd_str = f"{cd_mins} minute{'s' if cd_mins != 1 else ''}" if cd_mins < 60 else f"{cd_mins // 60} hour{'s' if cd_mins // 60 != 1 else ''}"
                text = (
                    "😔 <b>Hard Luck!</b>\n\n"
                    f"You picked <b>#{ticket_number:02d}</b>.\n\n"
                    f"#{ticket_number:02d} wasn't a winning number.\n\n"
                    f"Next attempt: in {cd_str}\n\n"
                    "💡 <i>Tip: Invite friends to earn more instant tickets without waiting!</i>"
                )
                buttons = [
                    [('👥 Invite Friends for Chances', 'referral_hub')],
                    [('🎟️ Redeem Promo Code', 'promo_redeem_prompt')],
                    [('🎁 Back to Giveaways', 'giveaways')]
                ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

        elif result.type == AttemptResultType.ALREADY_CLAIMED:
            cd_mins = math.ceil((getattr(gw, "cooldown_seconds", 3600) or 3600) / 60)
            cd_str = f"{cd_mins} minute{'s' if cd_mins != 1 else ''}" if cd_mins < 60 else f"{cd_mins // 60} hour{'s' if cd_mins // 60 != 1 else ''}"
            text = (
                "🔒 <b>Too late!</b>\n\n"
                f"Winning number <b>#{ticket_number:02d}</b> was just claimed\n"
                "by another participant.\n\n"
                f"⏱ You can try again in {cd_str}."
            )
            buttons = [[('🎁 Back to Giveaways', 'giveaways')]]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

        elif result.type == AttemptResultType.COOLDOWN_ACTIVE:
            rem_mins = math.ceil(result.remaining_cooldown_seconds / 60)
            time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
            cd_header = "Bonus ticket cooldown active" if getattr(result, "attempt_type", "FREE") == "BONUS" else "You're on cooldown"
            text = (
                f"⏱ <b>{cd_header}.</b>\n\n"
                f"You can try again in:\n<b>{time_str}</b>\n\n"
                "💡 <i>Want to play right now? Invite friends with your referral link to earn instant tickets!</i>"
            )
            buttons = [
                [('👥 Invite Friends for Chances', 'referral_hub')],
                [('🎟️ Redeem Promo Code', 'promo_redeem_prompt')],
                [('🎁 Back to Giveaways', 'giveaways')]
            ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

        elif result.type == AttemptResultType.ALREADY_WON:
            gw = gw_svc.get_giveaway(giveaway_id)
            prod_name_safe = html.escape(gw.product.name if gw and gw.product else (gw.name if gw else "Prize"))
            text = (
                "🏆 <b>You already won this Giveaway!</b>\n\n"
                f"🎁 <b>{prod_name_safe}</b>\n\n"
                "📦 Prize status: In My Orders"
            )
            buttons = [
                [('📦 My Orders', 'orders')],
                [('🎁 Back to Giveaways', 'giveaways')],
            ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

        elif result.type == AttemptResultType.EXPIRED_OR_ENDED:
            text = (
                "🎁 <b>This Giveaway has ended.</b>\n\n"
                "All prizes have already been claimed\n"
                "or the Giveaway is no longer accepting entries."
            )
            buttons = [[('🎁 Back to Giveaways', 'giveaways')]]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

        else:
            text = "⚠️ Invalid ticket selection or giveaway unavailable."
            buttons = [[('🎁 Back to Giveaways', 'giveaways')]]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    # ===========================================================================
    # Admin Giveaway Management (Phase 1E)
    # ===========================================================================

    def _render_admin_giveaways_menu(self, chat_id: int, db, message_id: int | None = None) -> None:
        text = (
            "🎁 <b>Giveaway Management</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Create and manage promotional giveaway campaigns.\n\n"
            "Select an option below:"
        )
        buttons = [
            [('➕ Create Giveaway', 'admin:gw:create_start')],
            [('📋 Manage Giveaways', 'admin:gw:list:1')],
            [('◀️ Admin Menu', 'admin_menu')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _render_admin_gw_product_select(
        self, chat_id: int, db, admin_uid: int, page: int = 1, message_id: int | None = None
    ) -> None:
        products = list(
            db.scalars(
                select(Product)
                .where(Product.is_active.is_(True), Product.availability.is_(True))
                .order_by(Product.name)
            )
        )
        if not products:
            text = (
                "⚠️ <b>No Eligible Products</b>\n\n"
                "There are no active, available products in the catalog to use as giveaway prizes."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Back', 'admin:giveaways')]]))
            return

        total_items = len(products)
        page_size = 6
        total_pages = max(1, math.ceil(total_items / page_size))
        page = max(1, min(page, total_pages))
        page_items = products[(page - 1) * page_size : page * page_size]

        rows: list[list[Any]] = []
        for prod in page_items:
            cost_str = f"{prod.supplier_cost} EGP" if prod.supplier_cost else "N/A"
            btn_text = f"🎁 {prod.name} (Cost: {cost_str})"
            rows.append([(btn_text, f"admin:gw:sel_prod:{prod.id}")])

        if total_pages > 1:
            prev_btn = ('◀️', f'admin:gw:create_prod_page:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'admin:gw:create_prod_page:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('◀️ Cancel', 'admin:giveaways')])
        text = (
            "🎁 <b>Create Giveaway — Step 1/5: Select Prize Product</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Choose an active product from your catalog to award as the giveaway prize:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_gw_select_product(
        self, chat_id: int, db, admin_uid: int, product_id: int, message_id: int | None = None
    ) -> None:
        product = db.get(Product, product_id)
        if product is None or not product.is_active or not product.availability:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Selected product is no longer available. Please select another product.",
                keyboard([[('◀️ Select Product', 'admin:gw:create_start')]])
            )
            return

        self._admin_states[admin_uid] = {
            "action": "gw_create_name",
            "product_id": product_id,
            "created_at": time.time(),
        }
        text = (
            f"🎁 <b>Create Giveaway — Step 1/5: Campaign Title</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Selected Prize: <b>{product.name}</b>\n"
            f"Wholesale Cost: <b>{product.supplier_cost} EGP</b>\n\n"
            "Please send the campaign title for this Giveaway (e.g. \"Gemini Pro — 18 Months\"):"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Cancel', 'admin:giveaways')]]))

    def _handle_admin_gw_skip_desc(self, chat_id: int, admin_uid: int, message_id: int | None = None) -> None:
        state = self._admin_states.get(admin_uid)
        if not state:
            self._render_admin_giveaways_menu(chat_id, self.db_factory(), message_id)
            return
        state["description"] = None
        state["action"] = "gw_create_tickets"
        text = (
            "🎟 <b>Create Giveaway — Step 3/5: Total Tickets</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "How many total ticket numbers should this giveaway have?\n\n"
            "💡 <i>Enter a number between 5 and 50 (e.g. 20):</i>"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Cancel', 'admin:giveaways')]]))

    def _handle_admin_gw_duration_select(
        self, chat_id: int, db, admin_uid: int, hours: int, message_id: int | None = None
    ) -> None:
        state = self._admin_states.get(admin_uid)
        if not state:
            self._render_admin_giveaways_menu(chat_id, db, message_id)
            return
        now = utc_now()
        state["starts_at"] = now.isoformat()
        state["ends_at"] = (now + timedelta(hours=hours)).isoformat() if hours > 0 else None
        state["is_scheduled"] = False
        self._render_admin_gw_preview(chat_id, db, admin_uid, message_id)

    def _handle_admin_gw_schedule_select(
        self, chat_id: int, db, admin_uid: int, delay_hours: int, duration_hours: int, message_id: int | None = None
    ) -> None:
        state = self._admin_states.get(admin_uid)
        if not state:
            self._render_admin_giveaways_menu(chat_id, db, message_id)
            return
        starts_at = utc_now() + timedelta(hours=delay_hours)
        ends_at = starts_at + timedelta(hours=duration_hours)
        state["starts_at"] = starts_at.isoformat()
        state["ends_at"] = ends_at.isoformat()
        state["is_scheduled"] = True
        self._render_admin_gw_preview(chat_id, db, admin_uid, message_id)

    def _render_admin_gw_preview(
        self, chat_id: int, db, admin_uid: int, message_id: int | None = None
    ) -> None:
        state = self._admin_states.get(admin_uid)
        if not state:
            self._render_admin_giveaways_menu(chat_id, db, message_id)
            return

        product = db.get(Product, state["product_id"])
        prod_name = product.name if product else "N/A"
        name = state["name"]
        desc = state.get("description") or ""
        ticket_count = state["ticket_count"]
        winner_count = state["winner_count"]
        prob = (winner_count / ticket_count) * 100 if ticket_count > 0 else 0
        prob_str = f"{prob:g}"

        starts_at = datetime.fromisoformat(state["starts_at"]) if state.get("starts_at") else utc_now()
        ends_at = datetime.fromisoformat(state["ends_at"]) if state.get("ends_at") else None
        is_scheduled = state.get("is_scheduled", False)

        starts_str = starts_at.strftime('%Y-%m-%d %H:%M UTC')
        ends_str = ends_at.strftime('%Y-%m-%d %H:%M UTC') if ends_at else "Until all prizes claimed"
        status_str = "🟡 SCHEDULED" if is_scheduled else "🟢 ACTIVE (Immediate)"

        desc_block = f"<i>{desc}</i>\n\n" if desc else ""
        text = (
            "🎁 <b>Giveaway Preview</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎁 <b>{name}</b>\n"
            f"{desc_block}"
            f"📦 <b>Prize:</b> {prod_name}\n"
            f"🏆 <b>Winners:</b> {winner_count}\n"
            f"🎟 <b>Tickets:</b> {ticket_count}\n"
            f"🎯 <b>Win Chance:</b> {prob_str}%\n"
            f"📅 <b>Starts:</b> {starts_str}\n"
            f"📅 <b>Ends:</b> {ends_str}\n"
            f"📊 <b>Status:</b> {status_str}\n\n"
            "⚠️ <i>Winning numbers are generated cryptographically and cannot be changed after creation.</i>"
        )
        confirm_cb = "admin:gw:create_confirm:schedule" if is_scheduled else "admin:gw:create_confirm:activate"
        confirm_btn_text = "⏰ Confirm & Schedule Giveaway" if is_scheduled else "✅ Confirm & Activate Giveaway"
        buttons = [
            [(confirm_btn_text, confirm_cb)],
            [('❌ Cancel', 'admin:giveaways')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_admin_gw_create_confirm(
        self, chat_id: int, db, admin_uid: int, action_type: str, message_id: int | None = None
    ) -> None:
        state = self._admin_states.pop(admin_uid, None)
        if not state or not state.get("product_id") or not state.get("name"):
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Giveaway creation session expired. Please start again.",
                keyboard([[('◀️ Back to Giveaways', 'admin:giveaways')]])
            )
            return

        starts_at = datetime.fromisoformat(state["starts_at"]) if state.get("starts_at") else utc_now()
        ends_at = datetime.fromisoformat(state["ends_at"]) if state.get("ends_at") else None

        gw_svc = GiveawayService(db, self.settings)
        try:
            gw = gw_svc.create_giveaway(
                name=state["name"],
                product_id=state["product_id"],
                ticket_count=state["ticket_count"],
                winner_count=state["winner_count"],
                starts_at=starts_at,
                ends_at=ends_at,
                description=state.get("description"),
            )
            if action_type == "activate":
                gw = gw_svc.activate_giveaway(gw.id)
                event_type = "GIVEAWAY_ACTIVATED"
            elif action_type == "schedule":
                gw = gw_svc.schedule_giveaway(gw.id, starts_at=starts_at, admin_user_id=admin_uid)
                event_type = "GIVEAWAY_SCHEDULED"
            else:
                event_type = "GIVEAWAY_CREATED"

            audit = AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type=event_type,
                details={
                    "giveaway_id": gw.id,
                    "name": gw.name,
                    "product_id": gw.product_id,
                    "ticket_count": gw.ticket_count,
                    "winner_count": gw.winner_count,
                    "status": gw.status,
                },
            )
            db.add(audit)
            db.commit()

            self._render_admin_giveaway_detail(chat_id, db, gw.id, 1, message_id)
        except Exception as exc:
            logger.error("admin_giveaway_creation_failed: %s", exc, exc_info=True)
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ Failed to create giveaway: {exc}",
                keyboard([[('◀️ Back to Giveaways', 'admin:giveaways')]])
            )

    def _render_admin_giveaway_list(
        self, chat_id: int, db, page: int = 1, message_id: int | None = None
    ) -> None:
        gws = list(db.scalars(select(Giveaway).order_by(Giveaway.created_at.desc())))
        if not gws:
            text = (
                "🎁 <b>Giveaways List</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "No giveaways found in the system.\n\n"
                "Create your first giveaway campaign below:"
            )
            buttons = [
                [('➕ Create Giveaway', 'admin:gw:create_start')],
                [('◀️ Back', 'admin:giveaways')],
            ]
            self._send_or_edit(chat_id, message_id, text, keyboard(buttons))
            return

        total_items = len(gws)
        page_size = 6
        total_pages = max(1, math.ceil(total_items / page_size))
        page = max(1, min(page, total_pages))
        page_items = gws[(page - 1) * page_size : page * page_size]

        status_emojis = {
            "ACTIVE": "🟢",
            "SCHEDULED": "🟡",
            "DRAFT": "⚪",
            "PAUSED": "⏸️",
            "ENDED": "🏁",
            "CANCELLED": "❌",
        }

        rows: list[list[Any]] = []
        for gw in page_items:
            emoji = status_emojis.get(gw.status, "⚪")
            claimed = len(gw.winners)
            btn_text = f"{emoji} {gw.name} ({claimed}/{gw.winner_count} 🏆)"
            rows.append([(btn_text, f"admin:gw:manage:{gw.id}:{page}")])

        if total_pages > 1:
            prev_btn = ('◀️', f'admin:gw:list:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'admin:gw:list:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('➕ Create Giveaway', 'admin:gw:create_start')])
        rows.append([('◀️ Back', 'admin:giveaways')])

        text = (
            f"🎁 <b>Giveaways ({total_items})</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Select a giveaway to inspect or manage:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _render_admin_giveaway_detail(
        self, chat_id: int, db, giveaway_id: int, list_page: int = 1, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        gw = gw_svc.get_giveaway(giveaway_id)
        if gw is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Giveaway not found.",
                keyboard([[('◀️ Back to List', f'admin:gw:list:{list_page}')]])
            )
            return

        status_emojis = {
            "ACTIVE": "🟢 ACTIVE",
            "SCHEDULED": "🟡 SCHEDULED",
            "DRAFT": "⚪ DRAFT",
            "PAUSED": "⏸️ PAUSED",
            "ENDED": "🏁 ENDED",
            "CANCELLED": "❌ CANCELLED",
        }
        status_badge = status_emojis.get(gw.status, gw.status)
        prod_name = gw.product.name if gw.product else "N/A"
        stats = gw_svc.get_giveaway_statistics(gw.id)

        starts_str = gw.starts_at.strftime('%Y-%m-%d %H:%M UTC') if gw.starts_at else "N/A"
        ends_str = gw.ends_at.strftime('%Y-%m-%d %H:%M UTC') if gw.ends_at else "Until claimed"

        gw_name_safe = html.escape(gw.name)
        desc_block = f"<i>{html.escape(gw.description)}</i>\n\n" if gw.description else ""
        text = (
            f"🎁 <b>{gw_name_safe}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"{desc_block}"
            f"📦 <b>Product:</b> {html.escape(prod_name)}\n"
            f"📊 <b>Status:</b> {status_badge}\n"
            f"🏆 <b>Winners:</b> {stats.claimed_winners} / {stats.winner_count}\n"
            f"🎟 <b>Tickets:</b> {stats.total_tickets}\n"
            f"📈 <b>Attempts:</b> {stats.total_attempts}\n"
            f"👥 <b>Participants:</b> {stats.unique_participants}\n"
            f"🎯 <b>Win Chance:</b> {stats.win_probability_percent}%\n"
            f"📅 <b>Starts:</b> {starts_str}\n"
            f"📅 <b>Ends:</b> {ends_str}"
        )

        rows: list[list[Any]] = []
        if gw.status == "ACTIVE":
            rows.append([
                ('⏸️ Pause', f'admin:gw:pause:{gw.id}'),
                ('⛔ End', f'admin:gw:end_conf:{gw.id}'),
                ('❌ Cancel', f'admin:gw:cancel_conf:{gw.id}')
            ])
            rows.append([
                ('📊 Statistics', f'admin:gw:stats:{gw.id}'),
                ('🏆 Winners', f'admin:gw:winners:{gw.id}'),
            ])
            rows.append([('🎟 Tickets', f'admin:gw:tickets:{gw.id}')])
        elif gw.status == "PAUSED":
            rows.append([
                ('▶️ Resume', f'admin:gw:resume:{gw.id}'),
                ('❌ Cancel', f'admin:gw:cancel_conf:{gw.id}'),
            ])
            rows.append([
                ('📊 Statistics', f'admin:gw:stats:{gw.id}'),
                ('🏆 Winners', f'admin:gw:winners:{gw.id}'),
            ])
            rows.append([('🎟 Tickets', f'admin:gw:tickets:{gw.id}')])
        elif gw.status == "SCHEDULED":
            rows.append([
                ('▶️ Activate Now', f'admin:gw:activate:{gw.id}'),
                ('❌ Cancel', f'admin:gw:cancel_conf:{gw.id}'),
            ])
            rows.append([('📊 Statistics', f'admin:gw:stats:{gw.id}')])
        elif gw.status == "ENDED":
            rows.append([
                ('📊 Statistics', f'admin:gw:stats:{gw.id}'),
                ('🏆 Winners', f'admin:gw:winners:{gw.id}'),
            ])
            rows.append([('🎟 Tickets Audit', f'admin:gw:tickets:{gw.id}')])
        elif gw.status == "CANCELLED":
            rows.append([
                ('📊 Statistics', f'admin:gw:stats:{gw.id}'),
                ('🏆 Winners', f'admin:gw:winners:{gw.id}'),
            ])

        rows.append([('◀️ Back to List', f'admin:gw:list:{list_page}')])
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_gw_pause(
        self, chat_id: int, db, admin_uid: int, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        try:
            gw_svc.pause_giveaway(giveaway_id)
            db.add(AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="GIVEAWAY_PAUSED",
                details={"giveaway_id": giveaway_id},
            ))
            db.commit()
        except Exception as exc:
            logger.warning("admin_pause_giveaway_failed: %s", exc)
        self._render_admin_giveaway_detail(chat_id, db, giveaway_id, 1, message_id)

    def _handle_admin_gw_resume(
        self, chat_id: int, db, admin_uid: int, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        try:
            gw_svc.activate_giveaway(giveaway_id)
            db.add(AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="GIVEAWAY_RESUMED",
                details={"giveaway_id": giveaway_id},
            ))
            db.commit()
        except Exception as exc:
            logger.warning("admin_resume_giveaway_failed: %s", exc)
        self._render_admin_giveaway_detail(chat_id, db, giveaway_id, 1, message_id)

    def _handle_admin_gw_activate_scheduled(
        self, chat_id: int, db, admin_uid: int, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        try:
            gw_svc.activate_giveaway(giveaway_id)
            db.add(AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="GIVEAWAY_ACTIVATED",
                details={"giveaway_id": giveaway_id},
            ))
            db.commit()
        except Exception as exc:
            logger.warning("admin_activate_scheduled_failed: %s", exc)
        self._render_admin_giveaway_detail(chat_id, db, giveaway_id, 1, message_id)

    def _render_admin_gw_end_confirm(
        self, chat_id: int, db, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw = db.get(Giveaway, giveaway_id)
        name = gw.name if gw else f"Giveaway #{giveaway_id}"
        text = (
            f"⚠️ <b>End Giveaway?</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Are you sure you want to end <b>{name}</b>?\n\n"
            "After ending:\n"
            "• No new participants or attempts will be accepted.\n"
            "• Unclaimed winning tickets will remain unclaimed.\n"
            "• Winning numbers cannot change."
        )
        buttons = [
            [('⚠️ Yes, End Giveaway', f'admin:gw:end:{giveaway_id}')],
            [('↩️ Back', f'admin:gw:manage:{giveaway_id}:1')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_admin_gw_end(
        self, chat_id: int, db, admin_uid: int, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        try:
            gw_svc.end_giveaway(giveaway_id)
            db.add(AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="GIVEAWAY_ENDED",
                details={"giveaway_id": giveaway_id},
            ))
            db.commit()
        except Exception as exc:
            logger.warning("admin_end_giveaway_failed: %s", exc)
        self._render_admin_giveaway_detail(chat_id, db, giveaway_id, 1, message_id)

    def _render_admin_gw_cancel_confirm(
        self, chat_id: int, db, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw = db.get(Giveaway, giveaway_id)
        name = gw.name if gw else f"Giveaway #{giveaway_id}"
        text = (
            f"⚠️ <b>Cancel Giveaway?</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Are you sure you want to cancel <b>{name}</b>?\n\n"
            "The campaign will be permanently marked as CANCELLED."
        )
        buttons = [
            [('⚠️ Yes, Cancel Giveaway', f'admin:gw:cancel:{giveaway_id}')],
            [('↩️ Back', f'admin:gw:manage:{giveaway_id}:1')],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_admin_gw_cancel(
        self, chat_id: int, db, admin_uid: int, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        try:
            gw_svc.cancel_giveaway(giveaway_id)
            db.add(AuditLog(
                actor_type="admin",
                actor_id=str(admin_uid),
                event_type="GIVEAWAY_CANCELLED",
                details={"giveaway_id": giveaway_id},
            ))
            db.commit()
        except Exception as exc:
            logger.warning("admin_cancel_giveaway_failed: %s", exc)
        self._render_admin_giveaway_detail(chat_id, db, giveaway_id, 1, message_id)

    def _render_admin_gw_stats(
        self, chat_id: int, db, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw_svc = GiveawayService(db, self.settings)
        gw = gw_svc.get_giveaway(giveaway_id)
        if gw is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Giveaway not found.",
                keyboard([[('◀️ Back', 'admin:gw:list:1')]])
            )
            return

        stats = gw_svc.get_giveaway_statistics(gw.id)
        text = (
            f"📊 <b>Giveaway Statistics</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🎁 <b>{gw.name}</b>\n\n"
            f"🎟 Total tickets: <b>{stats.total_tickets}</b>\n"
            f"🏆 Total winners: <b>{stats.winner_count}</b>\n"
            f"✅ Claimed prizes: <b>{stats.claimed_winners}</b>\n"
            f"⏳ Remaining prizes: <b>{stats.remaining_prizes}</b>\n\n"
            f"👥 Unique participants: <b>{stats.unique_participants}</b>\n"
            f"🎯 Total attempts: <b>{stats.total_attempts}</b>\n\n"
            f"😔 Losses: <b>{stats.losses}</b>\n"
            f"🏆 Wins: <b>{stats.wins}</b>\n"
            f"🔒 Already claimed: <b>{stats.already_claimed}</b>\n\n"
            f"🎯 Win probability: <b>{stats.win_probability_percent}%</b>"
        )
        buttons = [[('◀️ Back', f'admin:gw:manage:{gw.id}:1')]]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _render_admin_gw_winners(
        self, chat_id: int, db, giveaway_id: int, message_id: int | None = None
    ) -> None:
        gw = db.get(Giveaway, giveaway_id)
        if gw is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Giveaway not found.",
                keyboard([[('◀️ Back', 'admin:gw:list:1')]])
            )
            return

        gw_name_safe = html.escape(gw.name)
        text_lines = [
            f"🏆 <b>Giveaway Winners — {gw_name_safe}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Claimed: <b>{len(gw.winners)} / {gw.winner_count}</b>\n"
        ]

        if not gw.winners:
            text_lines.append("<i>No prizes claimed yet.</i>")
        else:
            for w in gw.winners:
                raw_u_name = w.user.first_name if w.user and w.user.first_name else (f"@{w.user.username}" if w.user and w.user.username else f"User #{w.user_id}")
                u_name = html.escape(raw_u_name)
                text_lines.append(
                    f"🎟 Ticket <b>#{w.ticket.number:02d}</b>\n"
                    f"👤 Winner: <b>{u_name}</b>\n"
                    f"📦 Prize Status: <b>{html.escape(w.fulfillment_status)}</b>\n"
                )

        buttons = [[('◀️ Back', f'admin:gw:manage:{gw.id}:1')]]
        self._send_or_edit(chat_id, message_id, "\n".join(text_lines), keyboard(buttons))

    def _render_admin_gw_tickets(
        self, chat_id: int, db, giveaway_id: int, message_id: int | None = None
    ) -> None:
        """Admin-only ticket overview.

        Security: caller MUST verify self._is_admin(user_id) before calling.
        Winning ticket visibility is scoped strictly to this admin path.
        Customer-facing handlers never call this method.

        For ACTIVE / PAUSED / SCHEDULED: shows winning tickets to admins so
        they can monitor the campaign in real time.
        For ENDED: shows the final audit view with WIN/LOSS labels.
        """

        gw = db.get(Giveaway, giveaway_id)
        if gw is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Giveaway not found.",
                keyboard([[('◀️ Back', 'admin:gw:list:1')]])
            )
            return

        tickets = sorted(gw.tickets, key=lambda t: t.number)
        is_ended = gw.status == "ENDED"

        gw_name_safe = html.escape(gw.name)

        if is_ended:
            # --- Final audit view ---
            text_lines = [
                f"🎟 <b>Ticket Audit — {gw_name_safe}</b>",
                "━━━━━━━━━━━━━━━━━━━━",
                "🏁 <b>Final Ticket Audit:</b>",
                "",
            ]
            for t in tickets:
                if t.is_winner:
                    if t.claimed_by_user_id is not None and t.winner_record:
                        u = t.winner_record.user
                        raw_name = u.first_name if u else f"User #{t.winner_record.user_id}"
                        u_name = html.escape(str(raw_name))
                        status_str = f"🏆 WIN — {u_name}"
                    else:
                        status_str = "🏆 WIN (Unclaimed)"
                else:
                    status_str = "LOSS"
                text_lines.append(f"#{t.number:02d} — {status_str}")
        else:
            # --- Live view: admins can see winning tickets ---
            total = len(tickets)
            winning_count = sum(1 for t in tickets if t.is_winner)
            claimed_count = sum(1 for t in tickets if t.claimed_by_user_id is not None)
            claimed_winners = sum(
                1 for t in tickets if t.is_winner and t.claimed_by_user_id is not None
            )
            remaining_prizes = winning_count - claimed_winners

            text_lines = [
                f"🎟 <b>Ticket Overview — {gw_name_safe}</b>",
                "━━━━━━━━━━━━━━━━━━━━",
                f"🏆 Winners: <b>{claimed_winners} / {winning_count}</b>",
                f"🎟 Claimed: <b>{claimed_count} / {total}</b>",
                f"🎁 Remaining prizes: <b>{remaining_prizes}</b>",
                "",
            ]
            for t in tickets:
                if t.is_winner:
                    if t.claimed_by_user_id is not None and t.winner_record:
                        u = t.winner_record.user
                        raw_name = u.first_name if u else f"User #{t.winner_record.user_id}"
                        u_name = html.escape(str(raw_name))
                        status_str = f"🏆 WIN — {u_name}"
                    else:
                        status_str = "🏆 Winning"
                else:
                    status_str = "Claimed" if t.claimed_by_user_id is not None else "Available"
                text_lines.append(f"#{t.number:02d} — {status_str}")

        buttons = [[('◀️ Back', f'admin:gw:manage:{gw.id}:1')]]
        self._send_or_edit(chat_id, message_id, "\n".join(text_lines), keyboard(buttons))

    def _show_account(self, chat_id: int, db, user: dict, message_id: int | None = None) -> None:
        uid = user["id"]
        account = db.scalar(select(User).where(User.telegram_user_id == uid))
        name = (account.first_name if account else None) or user.get("first_name") or "Customer"
        uname = f"@{user.get('username')}" if user.get("username") else "N/A"
        is_admin_user = self._is_admin(uid)
        role = "⭐ Administrator" if is_admin_user else "👤 Customer"

        wallet_balance_str = "0.00 EGP"
        completed_orders = 0
        total_orders = 0
        friends_joined = 0
        giveaway_tickets = 0
        available_boxes = 0
        member_since = "N/A"

        if account:
            if account.registered_at:
                member_since = account.registered_at.strftime("%Y-%m-%d")

            try:
                wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == account.id, UserWallet.currency == "EGP"))
                if not wallet:
                    from .services.wallet_service import WalletService
                    wallet = WalletService(db).get_or_create_wallet(account.id, "EGP")
                if wallet:
                    wallet_balance_str = f"{wallet.balance:.2f} {wallet.currency}"
            except Exception:
                pass

            try:
                total_orders = db.scalar(select(func.count(Order.id)).where(Order.user_id == account.id)) or 0
                completed_orders = db.scalar(
                    select(func.count(Order.id)).where(
                        Order.user_id == account.id,
                        Order.status == "FULFILLED",
                    )
                ) or 0
            except Exception:
                pass

            try:
                from .services.referral_service import ReferralService
                ref_svc = ReferralService(db, self.settings)
                dash = ref_svc.get_user_dashboard(uid)
                friends_joined = dash.get("friends_joined", 0)
                giveaway_tickets = sum(g.get("available_chances", 0) for g in dash.get("available_giveaways", []))
                available_boxes = dash.get("available_silver", 0) + dash.get("available_gold", 0)
            except Exception:
                pass

        text = (
            f"👤 <b>My Account</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>Profile Details:</b>\n"
            f"• <b>Name:</b> {html.escape(name)}\n"
            f"• <b>Username:</b> {uname}\n"
            f"• <b>Telegram ID:</b> <code>{uid}</code>\n"
            f"• <b>Role:</b> {role}\n"
            f"• <b>Member Since:</b> {member_since}\n\n"
            f"💳 <b>Wallet & Balance:</b>\n"
            f"• <b>Available Balance:</b> <code>{wallet_balance_str}</code>\n\n"
            f"📊 <b>Activity & Rewards:</b>\n"
            f"• 📦 <b>Orders:</b> {completed_orders} completed ({total_orders} total)\n"
            f"• 👥 <b>Friends Invited:</b> {friends_joined}\n"
            f"• 🎟️ <b>Giveaway Tickets:</b> {giveaway_tickets}\n"
            f"• 🎁 <b>Lucky Mystery Boxes:</b> {available_boxes}\n"
            f"━━━━━━━━━━━━━━━━━━━━"
        )
        miniapp_base = self.settings.get_effective_miniapp_url()
        buttons: list[list[Any]] = []
        if miniapp_base:
            buttons.append([{"text": "✨ Open Full Profile in Mini App 🚀", "web_app": {"url": f"{miniapp_base}/account"}}])
        buttons.append([('📦 My Orders', 'orders'), ('🛍️ Store', 'store')])
        buttons.append([('👥 Invite & Earn', 'referral_hub'), ('🎟️ Giveaways', 'giveaways')])
        if is_admin_user:
            buttons.append([('📊 Pricing Settings', 'admin_pricing')])
        buttons.append([self._support_button('📞 Support')])
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _show_support(self, chat_id: int, message_id: int | None = None) -> None:
        # Normalize: strip leading @ so we can build https://t.me/username without
        # producing the broken https://t.me/@username form.
        raw = (self.settings.support_username or "").strip()
        support_handle = raw.lstrip("@")  # empty string when not configured

        text = (
            "📞 Customer Support\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Need help with your order or have a question?\n\n"
            "💬 Contact our support team directly.\n\n"
            "Please include your Order ID when inquiring about an existing order."
        )

        # Build keyboard: URL contact button (when available) above the nav row.
        btn_rows: list[list[Any]] = []
        if support_handle:
            # keyboard() accepts raw dicts for URL buttons.
            contact_url = f"https://t.me/{support_handle}"
            btn_rows.append([{"text": "💬 Contact Support", "url": contact_url}])
        btn_rows.append([("📦 My Orders", "orders"), ("🛍️ Store", "store")])

        self._send_or_edit(chat_id, message_id, text, keyboard(btn_rows))

    def _get_bot_username(self) -> str:
        return get_bot_username(self.settings, self.client)

    def _handle_referral_start(self, db, chat_id: int, user: dict, ref_param: str) -> None:
        """Handle incoming /start ref_<referrer_tg_id> deep link."""
        from .services.referral_service import ReferralService
        from .models import ReferralChance, User
        uid = user["id"]
        raw_ref_id = ref_param[4:]  # strip 'ref_'
        if raw_ref_id.isdigit():
            referrer_tg_id = int(raw_ref_id)
            referrer_user = db.scalar(select(User).where(User.telegram_user_id == referrer_tg_id))
            referrer_username = referrer_user.username if referrer_user else None
            referrer_first_name = referrer_user.first_name if referrer_user else None
            referrer_last_name = referrer_user.last_name if referrer_user else None
            referrer_full_name = " ".join(p for p in [referrer_first_name, referrer_last_name] if p).strip()

            if referrer_username and referrer_full_name:
                referrer_display_str = f"@{referrer_username} ({referrer_full_name})"
            elif referrer_username:
                referrer_display_str = f"@{referrer_username}"
            elif referrer_full_name:
                referrer_display_str = referrer_full_name
            else:
                referrer_display_str = f"User #{referrer_tg_id}"
            referrer_display_safe = html.escape(referrer_display_str)

            ref_svc = ReferralService(db, self.settings)
            ref, status = ref_svc.register_referral(
                referrer_telegram_id=referrer_tg_id,
                referee_telegram_id=uid,
            )
            if status in {"SUCCESS", "SUCCESS_CAPPED"}:
                cfg = ref_svc.get_settings()
                reward_credited = False
                if status == "SUCCESS" and cfg.tier1_enabled and getattr(cfg, "tier1_reward_friend", True) and ref:
                    referee_chance = db.scalar(
                        select(ReferralChance.id).where(
                            ReferralChance.referral_id == ref.id,
                            ReferralChance.user_id == ref.referee_id,
                            ReferralChance.status == "AVAILABLE",
                        )
                    )
                    if referee_chance is not None:
                        reward_credited = True

                is_giveaway_mode = getattr(cfg, "tier1_reward_mode", "GIVEAWAY") == "GIVEAWAY"
                from .models import Giveaway
                active_gw = None
                if is_giveaway_mode:
                    if cfg.tier1_giveaway_id:
                        gw = db.get(Giveaway, cfg.tier1_giveaway_id)
                        if gw and gw.status == "ACTIVE":
                            active_gw = gw
                    if not active_gw:
                        # Global Giveaway Mode: find latest active giveaway
                        active_gw = db.scalar(
                            select(Giveaway)
                            .where(Giveaway.status == "ACTIVE")
                            .order_by(Giveaway.id.desc())
                        )

                miniapp_base = self.settings.get_effective_miniapp_url()
                referee_lang = self._get_user_lang(db, chat_id, user)
                referrer_lang = resolve_lang(referrer_user.language_code) if referrer_user else "en"
                is_wallet_mode = getattr(cfg, "tier1_reward_mode", "") == "WALLET"

                if is_wallet_mode:
                    wallet_amt = getattr(cfg, "tier1_wallet_amount", Decimal("0.00")) or Decimal("0.00")
                    friend_amt = getattr(cfg, "tier1_wallet_friend_amount", Decimal("0.00")) or Decimal("0.00")
                    friend_reward_enabled = getattr(cfg, "tier1_reward_friend", True)
                    friend_credited = (status == "SUCCESS") and cfg.tier1_enabled and friend_reward_enabled and (friend_amt > Decimal("0.00"))

                    welcome_text = t_referral_welcome_wallet(
                        referee_lang,
                        referrer_display_safe,
                        friend_credited,
                        friend_amt,
                    )
                    referee_btns = []
                    if miniapp_base:
                        referee_btns.append([{"text": t_btn("open_store_miniapp", referee_lang), "web_app": {"url": miniapp_base}}])
                        referee_btns.append([{"text": t_btn("my_wallet", referee_lang), "web_app": {"url": f"{miniapp_base}/wallet"}}])
                    else:
                        referee_btns.append([(t_btn("browse_store", referee_lang), "store")])
                        referee_btns.append([(t_btn("wallet", referee_lang), "wallet")])
                    self.client.send_message(chat_id, welcome_text, reply_markup=keyboard(referee_btns))

                    try:
                        friend_tag = f"@{user.get('username')}" if user.get("username") else (user.get("first_name") or ("صديق" if referrer_lang == "ar" else "A friend"))
                        referrer_credited = (status == "SUCCESS") and cfg.tier1_enabled and (wallet_amt > Decimal("0.00"))
                        referrer_msg = t_referrer_notification_wallet(
                            referrer_lang,
                            friend_tag,
                            referrer_credited,
                            wallet_amt,
                        )
                        referrer_btns = []
                        if miniapp_base:
                            referrer_btns.append([{"text": t_btn("my_wallet", referrer_lang), "web_app": {"url": f"{miniapp_base}/wallet"}}])
                            referrer_btns.append([{"text": t_btn("referral_hub", referrer_lang), "web_app": {"url": f"{miniapp_base}/account"}}])
                        else:
                            referrer_btns.append([(t_btn("wallet", referrer_lang), "wallet")])
                            referrer_btns.append([(t_btn("referral_hub", referrer_lang), "referral_hub")])
                        self.client.send_message(
                            referrer_tg_id,
                            referrer_msg,
                            reply_markup=keyboard(referrer_btns),
                        )
                    except Exception:
                        pass
                elif is_giveaway_mode and active_gw:
                    gw_name_safe = html.escape(active_gw.name)
                    if active_gw.product:
                        prize_details = active_gw.product.name
                    elif active_gw.description:
                        prize_details = active_gw.description
                    else:
                        prize_details = f"{active_gw.winner_count}x {active_gw.prize_type.capitalize()} Prize"
                    prize_details_safe = html.escape(prize_details)

                    welcome_text = t_referral_welcome_active_gw(
                        referee_lang,
                        referrer_display_safe,
                        gw_name_safe,
                        prize_details_safe,
                        reward_credited,
                    )

                    referee_btns = []
                    if miniapp_base:
                        referee_btns.append([{"text": t_btn("open_active_giveaway_miniapp", referee_lang), "web_app": {"url": f"{miniapp_base}/giveaways?id={active_gw.id}"}}])
                        referee_btns.append([{"text": t_btn("open_store_miniapp", referee_lang), "web_app": {"url": miniapp_base}}])
                    else:
                        referee_btns.append([(f"🎟 {t_btn('pick_lucky_number', referee_lang)} — {active_gw.name}", f"giveaway:{active_gw.id}")])
                        referee_btns.append([(t_btn("browse_store", referee_lang), "store")])
                    self.client.send_message(chat_id, welcome_text, reply_markup=keyboard(referee_btns))

                    # Referrer notification
                    try:
                        friend_tag = f"@{user.get('username')}" if user.get("username") else (user.get("first_name") or ("صديق" if referrer_lang == "ar" else "A friend"))
                        referrer_btns = []
                        if miniapp_base:
                            referrer_btns.append([{"text": t_btn("open_active_giveaway_miniapp", referrer_lang), "web_app": {"url": f"{miniapp_base}/giveaways?id={active_gw.id}"}}])
                            referrer_btns.append([{"text": t_btn("referral_hub", referrer_lang), "web_app": {"url": f"{miniapp_base}/account"}}])
                        else:
                            referrer_btns.append([(f"🎟 {t_btn('pick_lucky_number', referrer_lang)} — {active_gw.name}", f"giveaway:{active_gw.id}")])
                            referrer_btns.append([(t_btn("referral_hub", referrer_lang), "referral_hub")])

                        referrer_msg = t_referrer_notification_gw(
                            referrer_lang,
                            friend_tag,
                            gw_name_safe,
                            reward_credited,
                        )

                        self.client.send_message(
                            referrer_tg_id,
                            referrer_msg,
                            reply_markup=keyboard(referrer_btns),
                        )
                    except Exception:
                        pass
                elif is_giveaway_mode:
                    welcome_text = t_referral_welcome_global_gw(
                        referee_lang,
                        referrer_display_safe,
                        reward_credited,
                    )
                    referee_btns = []
                    if miniapp_base:
                        referee_btns.append([{"text": t_btn("open_giveaways_miniapp", referee_lang), "web_app": {"url": f"{miniapp_base}/giveaways"}}])
                        referee_btns.append([{"text": t_btn("open_store_miniapp", referee_lang), "web_app": {"url": miniapp_base}}])
                    else:
                        referee_btns.append([(t_btn("view_giveaways", referee_lang), "giveaways")])
                        referee_btns.append([(t_btn("browse_store", referee_lang), "store")])
                    self.client.send_message(chat_id, welcome_text, reply_markup=keyboard(referee_btns))

                    try:
                        friend_tag = f"@{user.get('username')}" if user.get("username") else (user.get("first_name") or ("صديق" if referrer_lang == "ar" else "A friend"))
                        referrer_msg = t_referrer_notification_gw(
                            referrer_lang,
                            friend_tag,
                            None,
                            reward_credited,
                        )
                        referrer_btns = []
                        if miniapp_base:
                            referrer_btns.append([{"text": t_btn("open_giveaways_miniapp", referrer_lang), "web_app": {"url": f"{miniapp_base}/giveaways"}}])
                            referrer_btns.append([{"text": t_btn("referral_hub", referrer_lang), "web_app": {"url": f"{miniapp_base}/account"}}])
                        else:
                            referrer_btns.append([(t_btn("view_giveaways", referrer_lang), "giveaways")])
                            referrer_btns.append([(t_btn("referral_hub", referrer_lang), "referral_hub")])
                        self.client.send_message(
                            referrer_tg_id,
                            referrer_msg,
                            reply_markup=keyboard(referrer_btns),
                        )
                    except Exception:
                        pass
                else:
                    welcome_text = t_referral_welcome_lucky_box(
                        referee_lang,
                        referrer_display_safe,
                    )
                    referee_btns = []
                    if miniapp_base:
                        referee_btns.append([{"text": t_btn("open_store_miniapp", referee_lang), "web_app": {"url": miniapp_base}}])
                    self.client.send_message(chat_id, welcome_text, reply_markup=keyboard(referee_btns) if referee_btns else None)
                    try:
                        friend_tag = f"@{user.get('username')}" if user.get("username") else (user.get("first_name") or ("صديق" if referrer_lang == "ar" else "A friend"))
                        referrer_msg = t_referrer_notification_lucky_box(
                            referrer_lang,
                            friend_tag,
                            earned_box=(status == "SUCCESS"),
                        )
                        self.client.send_message(
                            referrer_tg_id,
                            referrer_msg,
                        )
                    except Exception:
                        pass
        self._show_store(chat_id, db, user=user)

    def _show_referral_hub(self, chat_id: int, db, user: dict, message_id: int | None = None) -> None:
        """Display the customer referral dashboard and available lucky boxes."""
        from .services.referral_service import ReferralService
        import urllib.parse
        uid = user["id"]
        ref_svc = ReferralService(db, self.settings)
        dash = ref_svc.get_user_dashboard(uid)
        bot_username = self._get_bot_username()
        ref_link = f"https://t.me/{bot_username}?start=ref_{uid}"

        text = (
            "👥 <b>Invite Friends & Win Prizes!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Share your personal link with friends. When they join, you unlock Instant Lucky Boxes!\n\n"
            "🔗 <b>Your Personal Invite Link:</b>\n"
            f"<code>{ref_link}</code>\n\n"
            "📊 <b>Your Referral Stats:</b>\n"
            f"• 👥 Friends Joined: <b>{dash['friends_joined']}</b>\n"
            f"• 📦 Friends Purchased: <b>{dash['friends_purchased']}</b>\n\n"
            "🎟️ <b>Available Lucky Boxes:</b>\n"
            f"• 🥈 Silver Boxes (on friend join): <b>{dash['available_silver']}</b>\n"
            f"• 🥇 Gold Boxes (on first purchase): <b>{dash['available_gold']}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Tap below to open your lucky boxes or share your link!</i>"
        )

        buttons: list[list[Any]] = []
        box_row: list[Any] = []
        if dash["available_silver"] > 0:
            box_row.append((f"🎁 Open Silver Box ({dash['available_silver']})", "ref_open:SILVER"))
        if dash["available_gold"] > 0:
            box_row.append((f"🏆 Open Gold Box ({dash['available_gold']})", "ref_open:GOLD"))
        if box_row:
            buttons.append(box_row)

        for gw_item in dash.get("available_giveaways", []):
            gw_id = gw_item.get("giveaway_id")
            if gw_id:
                buttons.append([(f"🎟 Play {gw_item['giveaway_name']} ({gw_item['available_chances']} tickets)", f"giveaway:{gw_id}")])
            else:
                buttons.append([(f"🎟 Use Global Giveaway Ticket ({gw_item['available_chances']} left)", "giveaways")])

        share_msg = f"🎁 Get premium digital subscriptions, software, and gift cards at SubZone Market! Join via my link: {ref_link}"
        share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote(share_msg)}"
        buttons.append([{"text": "📤 Share Link with Friends", "url": share_url}])
        buttons.append([("🛍️ Store", "store"), ("👤 Account", "account")])

        miniapp_base = self.settings.get_effective_miniapp_url()
        if miniapp_base:
            lang = resolve_lang(user)
            btn_hub_text = "🚀 فتح مركز الإحالات بالتطبيق" if lang == "ar" else "🚀 Open Referral Hub in Mini App"
            buttons.insert(0, [{"text": btn_hub_text, "web_app": {"url": f"{miniapp_base}/account?tab=referral"}}])

        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _show_lucky_box_picker(self, chat_id: int, db, user: dict, tier: str, message_id: int | None = None) -> None:
        """Display the 3 mystery lucky boxes to pick from."""
        from .models import ReferralChance, User
        uid = user["id"]
        db_user = db.scalar(select(User).where(User.telegram_user_id == uid))
        if not db_user:
            return
        chance = db.scalar(
            select(ReferralChance)
            .where(
                ReferralChance.user_id == db_user.id,
                ReferralChance.tier == tier,
                ReferralChance.status == "AVAILABLE",
            )
            .order_by(ReferralChance.id.asc())
        )
        if not chance:
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ You don't have any available {tier.capitalize()} boxes right now.\n\nInvite more friends to earn more!",
                keyboard([[("👥 Referrals", "referral_hub"), ("🛍️ Store", "store")]])
            )
            return

        tier_title = "🥈 Silver Lucky Box" if tier == "SILVER" else "🥇 Gold Lucky Box"
        text = (
            f"🎁 <b>{tier_title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Pick one of the 3 mystery boxes below to reveal your prize!\n\n"
            "🍀 Good luck!"
        )
        buttons = [
            [
                ("📦 Box 1", f"ref_pick:{chance.id}:1"),
                ("📦 Box 2", f"ref_pick:{chance.id}:2"),
                ("📦 Box 3", f"ref_pick:{chance.id}:3"),
            ],
            [("◀️ Back to Referrals", "referral_hub")]
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_lucky_box_pick(self, chat_id: int, db, user: dict, chance_id: int, box_num: int, message_id: int | None = None) -> None:
        """Process picking a lucky box, determine win/loss, and reveal result."""
        from .models import User
        from .services.referral_service import ReferralService
        uid = user["id"]
        db_user = db.scalar(select(User).where(User.telegram_user_id == uid))
        if not db_user:
            return

        ref_svc = ReferralService(db, self.settings)
        try:
            res = ref_svc.claim_chance(user_id=db_user.id, chance_id=chance_id, chosen_box=box_num)
        except Exception as exc:
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ Unable to open box: {exc}",
                keyboard([[("👥 Referrals", "referral_hub")]])
            )
            return

        is_win = (res["result"] == "WIN")
        tier_icon = "🥈" if res["tier"] == "SILVER" else "🥇"

        if is_win:
            text = (
                f"🎉 <b>WINNER! {tier_icon} Box #{box_num} Revealed!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"Congratulations! You won:\n\n"
                f"<b>{res['reward_details']}</b>\n\n"
                "Thank you for inviting friends to SubZone Market!"
            )
        else:
            text = (
                f"😢 <b>Box #{box_num} Revealed... Empty!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "Hard luck this time! 🍀\n\n"
                f"{res['reward_details']}\n\n"
                "Keep inviting friends to unlock more boxes!"
            )

        buttons = [
            [("👥 Open Another / Stats", "referral_hub")],
            [("🛍️ Browse Store", "store")]
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))



    def _build_pagination_rows(
        self,
        page: int,
        total_pages: int,
        page_callback_prefix: str,
        cancel_callback: str,
        back_to_admin: bool = True,
    ) -> list[list[Any]]:
        rows: list[list[Any]] = []
        if total_pages > 1:
            prev_btn = ('◀️', f'{page_callback_prefix}:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'{page_callback_prefix}:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        nav_row = [('❌ Cancel', cancel_callback)]
        if back_to_admin:
            nav_row.append(('◀️ Admin Menu', 'admin_pricing'))
        rows.append(nav_row)
        return rows

    def _render_hide_products_list(self, chat_id: int, db, page: int = 1, message_id: int | None = None) -> None:
        products = list(
            db.scalars(
                select(Product)
                .where(Product.is_active.is_(True), Product.store_visible.is_(True))
                .order_by(Product.name)
            )
        )
        if not products:
            text = (
                "👁 No Visible Products\n\n"
                "All products are currently hidden."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Admin Menu', 'admin_pricing')]]))
            return

        total_items = len(products)
        total_pages = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))

        page_items = products[(page - 1) * ADMIN_PAGE_SIZE : page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            rows.append([(f"{prod.name} — {price} {prod.currency}", f"admin:hide_product:{prod.id}", emoji_id)])

        rows.extend(self._build_pagination_rows(page, total_pages, "admin:hide_page", "admin:visibility_cancel"))
        text = (
            "👁 Visible Products\n\n"
            "Choose a product to hide:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_hide_product_click(self, chat_id: int, db, product_id: int, admin_user_id: int, message_id: int | None = None) -> None:
        product = db.get(Product, product_id)
        if product is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product state has changed.\n\nPlease reopen the list and try again.",
                keyboard([[('🔄 Back to Visible Products', 'admin:hide_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        if not product.store_visible:
            self._send_or_edit(
                chat_id,
                message_id,
                f"ℹ️ Product is already hidden.\n\n{product.name}\n\nCustomers will no longer see this product in the store.",
                keyboard([[('🔄 Back to Visible Products', 'admin:hide_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        catalog = CatalogService(db, settings=self.settings)
        product, changed = catalog.set_product_visibility(product_id, visible=False, admin_telegram_id=admin_user_id)
        text = (
            f"🙈 Product Hidden\n\n"
            f"{product.name}\n\n"
            f"Customers will no longer see this product in the store."
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                [('🔄 Back to Visible Products', 'admin:hide_page:1')],
                [('◀️ Admin Menu', 'admin_pricing')]
            ])
        )

    def _render_show_products_list(self, chat_id: int, db, page: int = 1, message_id: int | None = None) -> None:
        products = list(
            db.scalars(
                select(Product)
                .where(Product.is_active.is_(True), Product.store_visible.is_(False))
                .order_by(Product.name)
            )
        )
        if not products:
            text = (
                "🙈 No Hidden Products\n\n"
                "All products are currently visible."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Admin Menu', 'admin_pricing')]]))
            return

        total_items = len(products)
        total_pages = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))

        page_items = products[(page - 1) * ADMIN_PAGE_SIZE : page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            rows.append([(f"{prod.name} — {price} {prod.currency}", f"admin:show_product:{prod.id}", emoji_id)])

        rows.extend(self._build_pagination_rows(page, total_pages, "admin:show_page", "admin:visibility_cancel"))
        text = (
            "🙈 Hidden Products\n\n"
            "Choose a product to show:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_show_product_click(self, chat_id: int, db, product_id: int, admin_user_id: int, message_id: int | None = None) -> None:
        product = db.get(Product, product_id)
        if product is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product state has changed.\n\nPlease reopen the list and try again.",
                keyboard([[('🔄 Back to Hidden Products', 'admin:show_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        if product.store_visible:
            self._send_or_edit(
                chat_id,
                message_id,
                f"ℹ️ Product is already visible.\n\n{product.name}\n\nThe product is now allowed to appear in the customer store.",
                keyboard([[('🔄 Back to Hidden Products', 'admin:show_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        catalog = CatalogService(db, settings=self.settings)
        product, changed = catalog.set_product_visibility(product_id, visible=True, admin_telegram_id=admin_user_id)
        warning = ""
        if not product.availability:
            warning = "\n\n⚠️ Note: Product is currently unavailable from the supplier, so customers will not be able to purchase it until supplier availability returns."

        text = (
            f"👁 Product Visible\n\n"
            f"{product.name}\n\n"
            f"The product is now allowed to appear in the customer store.{warning}"
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                [('🔄 Back to Hidden Products', 'admin:show_page:1')],
                [('◀️ Admin Menu', 'admin_pricing')]
            ])
        )

    def _render_price_products_list(self, chat_id: int, db, page: int = 1, message_id: int | None = None) -> None:
        products = list(
            db.scalars(
                select(Product)
                .where(Product.is_active.is_(True))
                .order_by(Product.name)
            )
        )
        if not products:
            text = (
                "📦 No Products\n\n"
                "There are currently no products to manage."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Admin Menu', 'admin_pricing')]]))
            return

        total_items = len(products)
        total_pages = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))

        page_items = products[(page - 1) * ADMIN_PAGE_SIZE : page * ADMIN_PAGE_SIZE]
        rows: list[list[Any]] = []
        for prod in page_items:
            price = resolve_final_price(prod)
            emoji_id = get_product_custom_emoji_id(prod.name)
            rows.append([(f"{prod.name} — {price} {prod.currency}", f"admin:change_price:{prod.id}", emoji_id)])

        rows.extend(self._build_pagination_rows(page, total_pages, "admin:price_page", "admin:price_cancel"))
        text = (
            "💰 Product Prices\n\n"
            "Choose a product:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_change_price_click(self, chat_id: int, db, product_id: int, admin_user_id: int, message_id: int | None = None) -> None:
        product = db.get(Product, product_id)
        if product is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product state has changed.\n\nPlease reopen the list and try again.",
                keyboard([[('🔄 Back to Product Prices', 'admin:price_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        current_price = resolve_final_price(product)
        cost_usdt = self._extract_product_cost_usdt(db, product)
        self._admin_states[admin_user_id] = {
            "action": "awaiting_price_input",
            "product_id": product.id,
            "product_name": product.name,
            "current_price": current_price,
            "currency": product.currency,
            "cost_usdt": cost_usdt,
            "chat_id": chat_id,
            "message_id": message_id,
            "created_at": time.time(),
        }

        cost_line = f"Original price:\n{cost_usdt} USDT\n\n" if cost_usdt is not None else ""
        text = (
            f"💰 Change Price\n\n"
            f"{product.name}\n\n"
            f"Current price:\n"
            f"{current_price} {product.currency}\n\n"
            f"{cost_line}"
            f"Send the new price:"
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([[('❌ Cancel', 'admin:price_cancel')]])
        )

    def _handle_admin_price_confirm_click(self, chat_id: int, db, product_id: int, admin_user_id: int, message_id: int | None = None) -> None:
        state = self._admin_states.get(admin_user_id)
        if not state or state.get("action") != "confirm_price_change" or state.get("product_id") != product_id:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ No active pending price change session found.\n\nPlease select a product and try again.",
                keyboard([[('🔄 Back to Product Prices', 'admin:price_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        new_price = state["new_price"]
        old_price = state["current_price"]
        currency = state["currency"]

        product = db.get(Product, product_id)
        if product is None:
            self._admin_states.pop(admin_user_id, None)
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product state has changed.\n\nPlease reopen the list and try again.",
                keyboard([[('🔄 Back to Product Prices', 'admin:price_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        catalog = CatalogService(db, settings=self.settings)
        try:
            product, bd = catalog.set_price_override(product_id, new_price)
        except ValueError as exc:
            self._admin_states.pop(admin_user_id, None)
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ Cannot set price: {exc}",
                keyboard([[('🔄 Back to Product Prices', 'admin:price_page:1'), ('◀️ Admin Menu', 'admin_pricing')]])
            )
            return

        self._admin_states.pop(admin_user_id, None)
        text = (
            f"✅ Price Updated\n\n"
            f"{product.name}\n\n"
            f"{old_price} {currency} → {new_price} {currency}"
        )
        self._send_or_edit(
            chat_id,
            message_id,
            text,
            keyboard([
                [('🔄 Back to Product Prices', 'admin:price_page:1')],
                [('◀️ Admin Menu', 'admin_pricing')]
            ])
        )

    def _render_admin_reorder_list(self, chat_id: int, db, page: int = 1, message_id: int | None = None) -> None:
        catalog = CatalogService(db, settings=self.settings)
        products = catalog.list_reorderable_products()
        if not products:
            text = "🔢 Store Catalog Display Order\n\nNo visible products found in the store."
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Catalogs', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')]]))
            return

        total_items = len(products)
        total_pages = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))

        start_idx = (page - 1) * ADMIN_PAGE_SIZE
        page_items = products[start_idx : start_idx + ADMIN_PAGE_SIZE]

        rows: list[list[Any]] = []
        for idx, prod in enumerate(page_items, start=start_idx + 1):
            emoji_id = get_product_custom_emoji_id(prod.name)
            prov_label = f" ({prod.provider.name})" if prod.provider else ""
            rows.append([(f"{idx}. {prod.name}{prov_label}", f"admin:reorder_sel:{prod.id}:{page}", emoji_id)])

        if total_pages > 1:
            prev_btn = ('◀️', f'admin:reorder:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'admin:reorder:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('◀️ Catalogs', 'admin:catmgr'), ('◀️ Admin Menu', 'admin_menu')])
        text = (
            "🔢 Store Catalog Display Order (Mixed)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Select a product from any provider to change its position in the store:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _render_admin_reorder_selected(
        self, chat_id: int, db, product_id: int, page: int = 1, message_id: int | None = None
    ) -> None:
        target = db.get(Product, product_id)
        if target is None or not target.store_visible or not target.is_active:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product state has changed.\n\nPlease reopen the list and try again.",
                keyboard([[('🔄 Back to Products', f'admin:reorder:{page}'), ('◀️ Catalogs', 'admin:catmgr')]])
            )
            return

        catalog = CatalogService(db, settings=self.settings)
        products = catalog.list_reorderable_products()
        total_items = len(products)

        current_pos = None
        for idx, p in enumerate(products, start=1):
            if p.id == target.id:
                current_pos = idx
                break

        if current_pos is None:
            self._send_or_edit(
                chat_id,
                message_id,
                "⚠️ Product is not in the visible products list.",
                keyboard([[('🔄 Back to Products', f'admin:reorder:{page}'), ('◀️ Catalogs', 'admin:catmgr')]])
            )
            return

        rows: list[list[Any]] = []
        # Quick Move Up / Down
        move_row = []
        if current_pos > 1:
            move_row.append(('⬆️ Move Up', f'admin:reorder_move:{target.id}:up:{page}'))
        if current_pos < total_items:
            move_row.append(('⬇️ Move Down', f'admin:reorder_move:{target.id}:down:{page}'))
        if move_row:
            rows.append(move_row)

        # Position quick-jump buttons (in rows of 5)
        pos_row: list[tuple[str, str]] = []
        for pos in range(1, total_items + 1):
            if pos == current_pos:
                pos_row.append((f"[{pos}]", "noop"))
            else:
                pos_row.append((f"Pos {pos}", f"admin:reorder_pos:{target.id}:{pos}:{page}"))
            if len(pos_row) == 5:
                rows.append(pos_row)
                pos_row = []
        if pos_row:
            rows.append(pos_row)

        rows.append([('◀️ Back to List', f'admin:reorder:{page}'), ('◀️ Catalogs', 'admin:catmgr')])

        prov_name = target.provider.name if target.provider else "Unknown"
        text = (
            f"🔢 Reorder Product\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Product:  {target.name}\n"
            f"Provider: 🏪 {prov_name}\n"
            f"Position: {current_pos} of {total_items}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Choose a quick action or select target position:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _handle_admin_reorder_move_click(
        self, chat_id: int, db, product_id: int, direction: str, page: int, admin_user_id: int, message_id: int | None = None
    ) -> None:
        catalog = CatalogService(db, settings=self.settings)
        products = catalog.list_reorderable_products()
        current_pos = None
        for idx, p in enumerate(products, start=1):
            if p.id == product_id:
                current_pos = idx
                break

        if current_pos is None:
            self._render_admin_reorder_list(chat_id, db, page=page, message_id=message_id)
            return

        new_pos = current_pos - 1 if direction == "up" else current_pos + 1
        if 1 <= new_pos <= len(products):
            catalog.reorder_product(product_id, new_pos, admin_telegram_id=admin_user_id)

        self._render_admin_reorder_selected(chat_id, db, product_id, page=page, message_id=message_id)

    def _handle_admin_reorder_pos_click(
        self, chat_id: int, db, product_id: int, new_position: int, page: int, admin_user_id: int, message_id: int | None = None
    ) -> None:
        catalog = CatalogService(db, settings=self.settings)
        try:
            catalog.reorder_product(product_id, new_position, admin_telegram_id=admin_user_id)
        except ValueError as exc:
            logger.warning("reorder_failed: %s", exc)

        self._render_admin_reorder_selected(chat_id, db, product_id, page=page, message_id=message_id)

    def _render_admin_approvals_list(
        self, chat_id: int, db, page: int = 1, message_id: int | None = None, slug: str | None = None
    ) -> None:
        """Render the list of pending catalog changes awaiting admin approval."""
        prov = None
        prov_id = None
        if slug:
            prov = db.scalar(select(Provider).where(Provider.slug == slug))
            if prov:
                prov_id = prov.id

        from .services.catalog_approval_service import CatalogApprovalService
        service = CatalogApprovalService(db)
        total_items = service.count_pending_changes(provider_id=prov_id)
        back_cb = f"admin:catmgr_menu:{slug}" if slug else "admin_menu"

        if total_items == 0:
            prov_text = f" for {prov.name}" if prov else ""
            text = (
                "🔔 Catalog Approvals\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"✅ No pending catalog changes{prov_text}."
            )
            self._send_or_edit(chat_id, message_id, text, keyboard([[('◀️ Back', back_cb)]]))
            return

        total_pages = max(1, math.ceil(total_items / ADMIN_PAGE_SIZE))
        page = max(1, min(page, total_pages))
        changes = service.list_pending_changes(provider_id=prov_id, page=page, page_size=ADMIN_PAGE_SIZE)

        rows: list[list[Any]] = []
        for ch in changes:
            prov_label = f"[{ch.provider.name}]" if ch.provider else ""
            prop = ch.proposed_data or {}
            curr = ch.current_data or {}

            if ch.change_type == "NEW_PRODUCT":
                name = prop.get("name", ch.supplier_product_id)
                price = prop.get("customer_price", "?")
                curr_symbol = prop.get("currency", "EGP")
                label = f"🆕 {prov_label} {name} ({price} {curr_symbol})"
            elif ch.change_type == "PRICE_CHANGE":
                product = ch.product
                name = product.name if product else ch.supplier_product_id
                old_p = curr.get("customer_price", "?")
                new_p = prop.get("customer_price", "?")
                label = f"💰 {prov_label} {name} ({old_p} ➔ {new_p})"
            elif ch.change_type == "PRODUCT_UPDATE":
                product = ch.product
                name = product.name if product else ch.supplier_product_id
                label = f"✏️ {prov_label} {name}"
            elif ch.change_type in ("PRODUCT_DISABLE", "PRODUCT_REMOVE"):
                product = ch.product
                name = product.name if product else ch.supplier_product_id
                label = f"🚫 {prov_label} {name}"
            else:
                label = f"📋 {prov_label} {ch.change_type}"

            cb = f"admin:approval_view:{ch.id}:{slug or ''}"
            rows.append([(label, cb)])

        cb_prefix = f"admin:catmgr_approvals:{slug}" if slug else "admin:approvals"
        if total_pages > 1:
            prev_btn = ('◀️', f'{cb_prefix}:{page - 1}') if page > 1 else (' ', 'noop')
            page_btn = (f'{page} / {total_pages}', 'noop')
            next_btn = ('▶️', f'{cb_prefix}:{page + 1}') if page < total_pages else (' ', 'noop')
            rows.append([prev_btn, page_btn, next_btn])

        rows.append([('◀️ Back', back_cb)])

        prov_header = f" [{prov.name}]" if prov else ""
        text = (
            f"🔔 Pending Catalog Approvals{prov_header} ({total_items})\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Select a proposed change to review and approve/reject:"
        )
        self._send_or_edit(chat_id, message_id, text, keyboard(rows))

    def _render_admin_approval_detail(
        self,
        chat_id: int,
        db,
        change_id: int,
        admin_user_id: int,
        message_id: int | None = None,
        back_slug: str | None = None,
    ) -> None:
        """Render detailed review screen for a single pending catalog change."""
        from .services.catalog_approval_service import CatalogApprovalService
        service = CatalogApprovalService(db)
        change = service.get_change(change_id)
        back_cb = f"admin:catmgr_approvals:{back_slug}:1" if back_slug else "admin:approvals:1"

        if change is None or change.status != "PENDING":
            status_text = change.status if change else "not found"
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ This change proposal is no longer pending ({status_text}).",
                keyboard([[('◀️ Back to Approvals', back_cb)]])
            )
            return

        prov_name = change.provider.name if change.provider else "Unknown"
        prop = change.proposed_data or {}
        curr = change.current_data or {}
        currency = prop.get("currency") or "EGP"

        if change.change_type == "NEW_PRODUCT":
            title = "🆕 New Product Proposal"
            name = prop.get("name", "Unnamed")
            cat_name = prop.get("category_name", "Digital Products")
            cost = prop.get("supplier_cost", "0")
            price = prop.get("customer_price", "0")
            avail = "✅ In Stock" if prop.get("availability") else "❌ Out of Stock"
            lines = [
                f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━",
                f"<b>Provider:</b> {prov_name}",
                f"<b>Product:</b> {name}",
                f"<b>Category:</b> {cat_name}",
                f"<b>Supplier Cost:</b> {cost} {currency}",
                f"<b>Proposed Selling Price:</b> {price} {currency}",
                f"<b>Availability:</b> {avail}",
            ]
            if prop.get("description"):
                lines.append(f"<b>Description:</b>\n{prop['description']}")
        elif change.change_type == "PRICE_CHANGE":
            title = "💰 Price Change Proposal"
            product = change.product
            name = product.name if product else prop.get("name", change.supplier_product_id)
            old_price = curr.get("customer_price", "?")
            new_price = prop.get("customer_price", "?")
            old_cost = curr.get("supplier_cost", "?")
            new_cost = prop.get("supplier_cost", "?")
            lines = [
                f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━",
                f"<b>Provider:</b> {prov_name}",
                f"<b>Product:</b> {name}",
                f"<b>Current Price:</b> {old_price} {currency}",
                f"<b>Proposed Price:</b> {new_price} {currency}",
                f"<b>Current Supplier Cost:</b> {old_cost} {currency}",
                f"<b>Proposed Supplier Cost:</b> {new_cost} {currency}",
            ]
        elif change.change_type == "PRODUCT_UPDATE":
            title = "✏️ Product Update Proposal"
            product = change.product
            name = product.name if product else prop.get("name", change.supplier_product_id)
            lines = [
                f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━",
                f"<b>Provider:</b> {prov_name}",
                f"<b>Product:</b> {name}",
            ]
            if prop.get("name") and prop["name"] != curr.get("name"):
                lines.append(f"<b>Name:</b> {curr.get('name')} ➔ {prop['name']}")
            if prop.get("description") != curr.get("description"):
                lines.append("<b>Description Updated</b>")
            if prop.get("duration") != curr.get("duration"):
                lines.append(f"<b>Duration:</b> {curr.get('duration')} ➔ {prop.get('duration')}")
            if prop.get("delivery_type") != curr.get("delivery_type"):
                lines.append(f"<b>Delivery:</b> {curr.get('delivery_type')} ➔ {prop.get('delivery_type')}")
        elif change.change_type in ("PRODUCT_DISABLE", "PRODUCT_REMOVE"):
            title = "🚫 Product Disable Proposal"
            product = change.product
            name = product.name if product else change.supplier_product_id
            lines = [
                f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━",
                f"<b>Provider:</b> {prov_name}",
                f"<b>Product:</b> {name}",
                "The supplier bot reported this product as inactive or removed from the catalog feed.",
            ]
        else:
            lines = [
                f"<b>Proposal: {change.change_type}</b>\n━━━━━━━━━━━━━━━━━━━━",
                f"<b>Provider:</b> {prov_name}",
            ]

        text = "\n".join(lines)
        slug_param = back_slug or ""
        buttons = [
            [('✅ Approve & Publish', f'admin:approve:{change.id}:{slug_param}')],
            [('❌ Reject Change', f'admin:reject:{change.id}:{slug_param}')],
            [('◀️ Back to Approvals', back_cb)],
        ]
        self._send_or_edit(chat_id, message_id, text, keyboard(buttons))

    def _handle_admin_approval_decision(
        self,
        chat_id: int,
        db,
        change_id: int,
        approve: bool,
        admin_user_id: int,
        message_id: int | None = None,
        back_slug: str | None = None,
    ) -> None:
        """Execute admin approval or rejection of a catalog change."""
        from .services.catalog_approval_service import CatalogApprovalService
        service = CatalogApprovalService(db)
        back_cb = f"admin:catmgr_approvals:{back_slug}:1" if back_slug else "admin:approvals:1"

        try:
            if approve:
                change = service.approve_change(change_id, admin_user_id)
                msg = f"✅ <b>Approved & Published!</b>\n\nCatalog change for <b>{change.supplier_product_id}</b> has been published to the official catalog."
            else:
                change = service.reject_change(change_id, admin_user_id)
                msg = f"❌ <b>Rejected</b>\n\nCatalog change for <b>{change.supplier_product_id}</b> has been discarded. The official catalog was not modified."

            buttons = [
                [('◀️ Back to Approvals', back_cb)],
                [('◀️ Admin Menu', 'admin_menu')],
            ]
            self._send_or_edit(chat_id, message_id, msg, keyboard(buttons))
        except Exception as exc:
            logger.warning("admin_approval_decision_failed: change_id=%s exc=%s", change_id, exc)
            self._send_or_edit(
                chat_id,
                message_id,
                f"⚠️ <b>Action Failed</b>\n\n{exc}",
                keyboard([[('◀️ Back to Approvals', back_cb)]])
            )

    def _send_or_edit(self, chat_id: int, message_id: int | None, text: str, markup: dict | None = None) -> None:
        if message_id:
            try:
                self.client.edit_message_text(chat_id, message_id, text, markup)
                return
            except TelegramApiError as exc:
                if "message is not modified" in str(exc).lower():
                    return
        self.client.send_message(chat_id, text, markup)


class TelegramPollingWorker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = TelegramClient(settings)
        self.bot = TelegramBot(settings, self.client)
        self._stop = asyncio.Event()

    async def run(self) -> None:
        offset: int | None = None
        while not self._stop.is_set():
            try:
                updates = await asyncio.to_thread(self.client.get_updates, offset)
                for update in updates:
                    offset = int(update["update_id"]) + 1
                    try:
                        await asyncio.to_thread(self.bot.handle_update, update)
                    except Exception:
                        logger.exception("telegram_update_error: update_id=%s", update.get("update_id"))
            except TelegramApiError:
                logger.exception("telegram_polling_failed")
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("telegram_polling_unexpected_error")
                await asyncio.sleep(5)

    async def stop(self) -> None:
        self._stop.set()
