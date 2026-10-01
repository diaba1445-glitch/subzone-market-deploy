"""app/services/welcome_service.py

Configurable New User Welcome / Onboarding message service for SubZone Telegram Store Bot.

Provides:
  - Welcome configuration retrieval & updates (singleton pattern, id=1).
  - Telegram HTML validation & sanitization.
  - Safe test delivery to Admin account.
  - Idempotent one-time delivery to eligible new customers on /start.
  - Concurrency & locking protection against duplicate deliveries.
  - Complete admin audit logging.
"""
from __future__ import annotations

import html
import logging
import threading
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AdminUser, AuditLog, NewUserWelcomeConfig, User
from ..telegram import TelegramApiError, TelegramClient

logger = logging.getLogger(__name__)

# Canonical initial default welcome content (approved SubZone payment tutorial)
DEFAULT_WELCOME_MESSAGE_TEXT: str = (
    "💳 <b>أكتر من حد سألنا طريقة الدفع بتتم إزاي؟</b> 👀\n\n"
    "عشان تكون الخطوات واضحة للجميع، دي طريقة الدفع بالتفصيل في الصورة 👆\n\n"
    "<b>باختصار:</b>\n\n"
    "1️⃣ افتح الـ <b>Store</b> واختار المنتج.\n\n"
    "2️⃣ حدد الكمية واضغط <b>Proceed to Payment</b>.\n\n"
    "3️⃣ اختار المحفظة واكتب رقمها، ثم اضغط <b>Confirm &amp; Request Payment</b>.\n\n"
    "4️⃣ هتوصلك رسالة <b>طلب سحب</b> على رقم المحفظة.\n\n"
    "5️⃣ اطلب <code>*9*1#</code> من نفس خط المحفظة.\n\n"
    "6️⃣ أدخل <b>الرقم السري للمحفظة</b> لتأكيد العملية.\n\n"
    "7️⃣ بعد نجاح الدفع، انتظر تأكيد الطلب واستلام المنتج تلقائيا. ⚡\n\n"
    "<i>بيتم سحب ثمن المنتج + 5ج رسوم عملية السحب</i>\n\n"
    "⚠️ <b>مهم:</b>\n"
    "متشاركش الرقم السري للمحفظة مع أي شخص، ولو تم خصم المبلغ بالفعل متدفعش مرة تانية.\n\n"
    "📌 <b>الصورة فوق فيها الخطوات بالترتيب وبالتفصيل.</b>"
)

DEFAULT_WELCOME_IMAGE_URL: str = "/uploads/subzone_welcome_default.webp"

# In-flight delivery lock to prevent race conditions across parallel threads
_in_flight_lock = threading.Lock()
_in_flight_welcome_users: set[int] = set()


# ---------------------------------------------------------------------------
# Telegram HTML Validation & Sanitization
# ---------------------------------------------------------------------------

class TelegramHTMLValidator(HTMLParser):
    """Validates that a string adheres strictly to Telegram's supported HTML tags and structure."""

    ALLOWED_TAGS = {
        "b", "strong",
        "i", "em",
        "u", "ins",
        "s", "strike", "del",
        "a",
        "code", "pre",
        "blockquote",
        "tg-spoiler", "span",
        "tg-emoji",
    }

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower not in self.ALLOWED_TAGS:
            self.errors.append(f"Unsupported HTML tag <{tag}> for Telegram.")
            return

        if tag_lower == "a":
            attr_dict = dict(attrs)
            href = attr_dict.get("href")
            if not href or not href.strip():
                self.errors.append("Tag <a> must include a non-empty href attribute.")
            elif not (href.startswith("http://") or href.startswith("https://") or href.startswith("tg://")):
                self.errors.append(f"Invalid URL protocol in <a href='{href}'>. Allowed: http, https, tg.")

        self.stack.append(tag_lower)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower not in self.ALLOWED_TAGS:
            return

        if not self.stack:
            self.errors.append(f"Unexpected closing tag </{tag}> with no matching opening tag.")
        elif self.stack[-1] == tag_lower:
            self.stack.pop()
        else:
            self.errors.append(f"Mismatched closing tag </{tag}>, expected </{self.stack[-1]}>.")

    def validate(self, text: str) -> list[str]:
        try:
            self.feed(text)
            if self.stack:
                for unclosed in reversed(self.stack):
                    self.errors.append(f"Unclosed tag <{unclosed}>.")
        except Exception as exc:
            self.errors.append(f"HTML parse error: {exc}")
        return self.errors


def validate_telegram_html(text: str) -> list[str]:
    """Return a list of validation error strings, or empty list if valid."""
    if not text or not text.strip():
        return ["Message text cannot be empty."]
    validator = TelegramHTMLValidator()
    return validator.validate(text)


def build_welcome_reply_markup(
    button_text: str | None,
    button_url: str | None,
    settings: Settings | None = None,
) -> dict[str, Any] | None:
    """Build Telegram inline keyboard reply markup for welcome message."""
    if not (button_text and button_url):
        return None

    clean_text = button_text.strip()
    clean_url = button_url.strip()
    if not clean_text or not clean_url:
        return None

    # Upgrade product deep links to Mini App URL if configured
    if settings is not None:
        miniapp_base = settings.get_effective_miniapp_url()
        if miniapp_base:
            import re
            m = re.search(r"[?&](?:start|startapp)=prod_(\d+)", clean_url)
            if m:
                clean_url = f"{miniapp_base}?product_id={m.group(1)}"

    if clean_url.startswith("https://") and not clean_url.startswith("https://t.me/"):
        return {
            "inline_keyboard": [
                [{"text": clean_text, "web_app": {"url": clean_url}}]
            ]
        }

    return {
        "inline_keyboard": [
            [{"text": clean_text, "url": clean_url}]
        ]
    }


# ---------------------------------------------------------------------------
# Welcome Service
# ---------------------------------------------------------------------------

class WelcomeService:
    """Read, configure, and safely deliver the New User Welcome Message."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_config(self) -> NewUserWelcomeConfig:
        """Retrieve current singleton NewUserWelcomeConfig or create it with canonical defaults."""
        config = self.db.get(NewUserWelcomeConfig, NewUserWelcomeConfig.SINGLETON_ID)
        if config is None:
            now = datetime.now(UTC)
            config = NewUserWelcomeConfig(
                id=NewUserWelcomeConfig.SINGLETON_ID,
                is_enabled=False,
                message_text=DEFAULT_WELCOME_MESSAGE_TEXT,
                image_url=DEFAULT_WELCOME_IMAGE_URL,
                button_text=None,
                button_url=None,
                created_at=now,
                updated_at=now,
                updated_by="system",
            )
            self.db.add(config)
            self.db.commit()
            self.db.refresh(config)
        return config

    def update_config(
        self,
        *,
        is_enabled: bool | None = None,
        message_text: str | None = None,
        image_url: str | None = None,
        clear_image: bool = False,
        button_text: str | None = None,
        button_url: str | None = None,
        clear_button: bool = False,
        admin_user: AdminUser | None = None,
        client_ip: str | None = None,
    ) -> NewUserWelcomeConfig:
        """Update welcome configuration with strict HTML validation and audit logging."""
        config = self.get_config()
        admin_identifier = admin_user.username if admin_user else "system"
        admin_id = admin_user.id if admin_user else None

        changes: dict[str, Any] = {}

        if is_enabled is not None and is_enabled != config.is_enabled:
            changes["is_enabled"] = {"old": config.is_enabled, "new": is_enabled}
            config.is_enabled = is_enabled

        if message_text is not None:
            clean_text = message_text.strip()
            errs = validate_telegram_html(clean_text)
            if errs:
                raise ValueError("; ".join(errs))
            if clean_text != config.message_text:
                changes["message_text_length"] = {"old": len(config.message_text), "new": len(clean_text)}
                config.message_text = clean_text

        if clear_image:
            if config.image_url is not None:
                changes["image_url"] = {"old": config.image_url, "new": None}
                config.image_url = None
        elif image_url is not None:
            clean_img = image_url.strip() or None
            if clean_img != config.image_url:
                changes["image_url"] = {"old": config.image_url, "new": clean_img}
                config.image_url = clean_img

        if clear_button:
            if config.button_text is not None or config.button_url is not None:
                changes["button"] = {"old": f"{config.button_text} -> {config.button_url}", "new": None}
                config.button_text = None
                config.button_url = None
        else:
            if button_text is not None:
                clean_btn_text = button_text.strip() or None
                if clean_btn_text != config.button_text:
                    changes["button_text"] = {"old": config.button_text, "new": clean_btn_text}
                    config.button_text = clean_btn_text
            if button_url is not None:
                clean_btn_url = button_url.strip() or None
                if clean_btn_url != config.button_url:
                    changes["button_url"] = {"old": config.button_url, "new": clean_btn_url}
                    config.button_url = clean_btn_url

        now = datetime.now(UTC)
        config.updated_at = now
        config.updated_by = admin_identifier

        if changes:
            self.db.add(
                AuditLog(
                    order_id=None,
                    actor_type="admin",
                    actor_id=str(admin_id or 0),
                    event_type="NEW_USER_WELCOME_CONFIG_UPDATED",
                    from_state="active" if config.is_enabled else "inactive",
                    to_state="active" if config.is_enabled else "inactive",
                    details={
                        "changes": changes,
                        "ip_address": client_ip,
                        "updated_by": admin_identifier,
                    },
                )
            )

        self.db.commit()
        self.db.refresh(config)
        return config

    def reset_config(
        self,
        *,
        admin_user: AdminUser | None = None,
        client_ip: str | None = None,
    ) -> NewUserWelcomeConfig:
        """Reset welcome message configuration to canonical defaults."""
        config = self.get_config()
        admin_identifier = admin_user.username if admin_user else "system"
        admin_id = admin_user.id if admin_user else None

        now = datetime.now(UTC)
        config.message_text = DEFAULT_WELCOME_MESSAGE_TEXT
        config.image_url = DEFAULT_WELCOME_IMAGE_URL
        config.button_text = None
        config.button_url = None
        config.updated_at = now
        config.updated_by = admin_identifier

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_id or 0),
                event_type="NEW_USER_WELCOME_CONFIG_RESET",
                from_state="custom",
                to_state="default",
                details={
                    "action": "reset_to_default",
                    "ip_address": client_ip,
                    "updated_by": admin_identifier,
                },
            )
        )
        self.db.commit()
        self.db.refresh(config)
        return config

    def send_test(
        self,
        *,
        target_telegram_user_id: int,
        settings: Settings,
    ) -> dict[str, Any]:
        """Send the exact currently configured welcome message to an Admin Telegram account.

        Does NOT create a customer, does NOT alter new_user_welcome_seen, and does NOT
        count as an onboarding delivery.
        """
        config = self.get_config()
        client = TelegramClient(settings)
        reply_markup = build_welcome_reply_markup(config.button_text, config.button_url, settings=settings)

        warning: str | None = None
        has_image = bool(config.image_url)

        if config.image_url:
            try:
                client.send_photo(
                    target_telegram_user_id,
                    photo=config.image_url.strip(),
                    caption=config.message_text,
                    reply_markup=reply_markup,
                )
            except Exception as photo_exc:
                err_text = str(photo_exc)
                if "failed to get HTTP URL content" in err_text or "404" in err_text or "not found" in err_text.lower():
                    logger.warning("Welcome test photo delivery failed (%s), falling back to text", photo_exc)
                    warning = "Attached image could not be loaded (HTTP 404 / unreachable). Sent text-only preview. Please check image URL."
                    has_image = False
                    client.send_message(target_telegram_user_id, text=config.message_text, reply_markup=reply_markup)
                else:
                    raise
        else:
            client.send_message(target_telegram_user_id, text=config.message_text, reply_markup=reply_markup)

        return {
            "success": True,
            "test_sent_to": target_telegram_user_id,
            "has_image": has_image,
            "warning": warning,
        }

    def maybe_send_welcome(
        self,
        chat_id: int,
        user_dict: dict[str, Any],
        client: TelegramClient,
        settings: Settings,
    ) -> bool:
        """Idempotently deliver the welcome message if feature is ON and user has not seen it.

        Concurrency & Invariant Guarantees:
          - Only runs when NewUserWelcomeConfig.is_enabled is True.
          - Never sends to users where new_user_welcome_seen is True.
          - Protected by in-flight memory guard + with_for_update row lock to ensure
            concurrent /start requests from the same new customer deliver at most once.
          - If Telegram delivery fails, logs error, leaves new_user_welcome_seen = False,
            and allows /start to proceed unimpeded so user can receive it on next /start.
        """
        tg_uid = user_dict.get("id")
        if not tg_uid:
            return False

        # Fast-path check: Is the feature enabled?
        config = self.get_config()
        if not config.is_enabled:
            return False

        # Concurrency guard: Avoid duplicate delivery if concurrent /start requests hit at once
        with _in_flight_lock:
            if tg_uid in _in_flight_welcome_users:
                logger.info("new_user_welcome_in_flight_skip: tg_uid=%s", tg_uid)
                return False
            _in_flight_welcome_users.add(tg_uid)

        try:
            # Query user row with locking
            db_user = self.db.scalar(
                select(User)
                .where(User.telegram_user_id == tg_uid)
                .with_for_update()
            )
            if not db_user:
                logger.warning("new_user_welcome_user_not_found: tg_uid=%s", tg_uid)
                return False

            if db_user.new_user_welcome_seen:
                # User has already received or seen the welcome message
                return False

            reply_markup = build_welcome_reply_markup(config.button_text, config.button_url, settings=settings)

            # Attempt Telegram delivery
            try:
                if config.image_url:
                    try:
                        client.send_photo(
                            chat_id,
                            photo=config.image_url.strip(),
                            caption=config.message_text,
                            reply_markup=reply_markup,
                        )
                    except Exception as photo_exc:
                        err_text = str(photo_exc)
                        if "failed to get HTTP URL content" in err_text or "404" in err_text or "not found" in err_text.lower():
                            logger.warning(
                                "Welcome photo delivery failed (%s), falling back to text message: tg_uid=%s",
                                photo_exc, tg_uid,
                            )
                            client.send_message(chat_id, text=config.message_text, reply_markup=reply_markup)
                        else:
                            raise
                else:
                    client.send_message(chat_id, text=config.message_text, reply_markup=reply_markup)
            except Exception as delivery_exc:
                logger.error(
                    "new_user_welcome_delivery_failed: tg_uid=%s chat_id=%s exc=%s",
                    tg_uid, chat_id, delivery_exc,
                    exc_info=True,
                )
                self.db.rollback()
                return False

            # Mark seen and commit atomically
            db_user.new_user_welcome_seen = True
            self.db.commit()
            logger.info("new_user_welcome_delivered_success: tg_uid=%s chat_id=%s", tg_uid, chat_id)
            return True

        except Exception as outer_exc:
            logger.error("new_user_welcome_unexpected_error: tg_uid=%s exc=%s", tg_uid, outer_exc, exc_info=True)
            self.db.rollback()
            return False
        finally:
            with _in_flight_lock:
                _in_flight_welcome_users.discard(tg_uid)
