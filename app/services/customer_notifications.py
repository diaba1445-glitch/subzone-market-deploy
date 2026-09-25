"""app/services/customer_notifications.py

New customer notification service for SubZone.

Architecture:
- enqueue_new_customer_notification() is called when a new customer registers
  (via upsert_user in OrderService). It enqueues a PENDING NotificationDelivery row
  with idempotency_key="new_customer:{telegram_user_id}".
  Uses a SAVEPOINT (db.begin_nested()) to protect against concurrent duplicate registrations.

- deliver_pending_customer_notifications() runs in periodic jobs (jobs.py).
  Delivers PENDING/FAILED notifications to the dedicated "# 👤 New Customers"
  Telegram Forum Topic in the SubZone Support group.
  If the topic doesn't exist yet, it is automatically created via support_client.create_forum_topic().

- CustomerNotificationSettings singleton table stores the ON/OFF toggle and topic_thread_id.
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..logging_config import log_event
from ..models import CustomerNotificationSettings, NotificationDelivery, User

if TYPE_CHECKING:
    from ..config import Settings
    from ..support_bot import SupportTelegramClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NOTIFICATION_TYPE_NEW_CUSTOMER = "NEW_CUSTOMER"
CUSTOMER_NOTIFICATION_CHANNEL = "telegram_group"
DEFAULT_TOPIC_NAME = "👤 New Customers"
DEFAULT_TOPIC_COLOR = 0x6FB9F0  # Blue
MAX_DELIVERY_ATTEMPTS = 5


# ---------------------------------------------------------------------------
# Settings Service
# ---------------------------------------------------------------------------

class CustomerNotificationSettingsService:
    """Manages the CustomerNotificationSettings singleton record."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_settings(self) -> CustomerNotificationSettings:
        """Fetch or initialize the singleton settings row."""
        row = self.db.get(
            CustomerNotificationSettings, CustomerNotificationSettings.SINGLETON_ID
        )
        if row is None:
            row = CustomerNotificationSettings(
                id=CustomerNotificationSettings.SINGLETON_ID,
                new_customer_enabled=True,
                topic_thread_id=None,
                topic_name=DEFAULT_TOPIC_NAME,
                updated_at=datetime.now(UTC),
                updated_by="system",
            )
            self.db.add(row)
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()
                row = self.db.get(
                    CustomerNotificationSettings, CustomerNotificationSettings.SINGLETON_ID
                )
        return row

    def update_settings(
        self,
        new_customer_enabled: bool | None = None,
        topic_thread_id: int | None = None,
        topic_name: str | None = None,
        updated_by: str = "system",
    ) -> CustomerNotificationSettings:
        """Update notification toggle or topic configuration."""
        settings = self.get_settings()
        if new_customer_enabled is not None:
            settings.new_customer_enabled = new_customer_enabled
        if topic_thread_id is not None:
            # 0 or negative is treated as None (cleared)
            settings.topic_thread_id = topic_thread_id if topic_thread_id > 0 else None
        if topic_name is not None and topic_name.strip():
            settings.topic_name = topic_name.strip()[:128]
        settings.updated_at = datetime.now(UTC)
        settings.updated_by = updated_by
        self.db.commit()
        self.db.refresh(settings)
        return settings

    def sync_or_create_topic(
        self,
        support_client: "SupportTelegramClient",
        chat_id: int,
        updated_by: str = "system",
    ) -> int | None:
        """Ensure the Forum Topic exists in the Telegram supergroup."""
        # Row lock if supported to serialize concurrent topic creation across workers
        try:
            settings = self.db.scalar(
                select(CustomerNotificationSettings)
                .where(CustomerNotificationSettings.id == CustomerNotificationSettings.SINGLETON_ID)
                .with_for_update()
            )
        except Exception:
            settings = self.get_settings()

        if settings is None:
            settings = self.get_settings()

        if settings.topic_thread_id:
            return settings.topic_thread_id

        topic_name = settings.topic_name or DEFAULT_TOPIC_NAME
        try:
            res = support_client.create_forum_topic(
                chat_id=chat_id,
                name=topic_name,
                icon_color=DEFAULT_TOPIC_COLOR,
            )
            thread_id = res.get("message_thread_id") if isinstance(res, dict) else None
            if thread_id:
                settings.topic_thread_id = int(thread_id)
                settings.updated_at = datetime.now(UTC)
                settings.updated_by = updated_by
                self.db.commit()
                log_event(
                    logger,
                    "CUSTOMER_NOTIFICATION_TOPIC_CREATED",
                    chat_id=chat_id,
                    thread_id=thread_id,
                    name=topic_name,
                )
                return int(thread_id)
        except Exception as exc:
            logger.warning(
                "customer_notification_topic_create_failed: chat_id=%s exc=%s",
                chat_id,
                exc,
            )
        return None


# ---------------------------------------------------------------------------
# Enqueue (called when a new user is created in orders.py)
# ---------------------------------------------------------------------------

def enqueue_new_customer_notification(
    db: Session,
    user: User,
    settings: "Settings",
) -> NotificationDelivery | None:
    """Enqueue an outbox notification for a newly registered customer.

    Uses a SAVEPOINT so that duplicate inserts or setting checks never poison
    the outer transaction.
    """
    settings_svc = CustomerNotificationSettingsService(db)
    cfg = settings_svc.get_settings()
    if not cfg.new_customer_enabled:
        log_event(
            logger,
            "NEW_CUSTOMER_NOTIFICATION_SKIPPED_DISABLED",
            telegram_user_id=user.telegram_user_id,
        )
        return None

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        log_event(
            logger,
            "NEW_CUSTOMER_NOTIFICATION_SKIPPED_NO_DESTINATION",
            telegram_user_id=user.telegram_user_id,
        )
        return None

    # Count total customers in the database (safely falling back to 0 if query fails)
    try:
        total_customers = db.scalar(select(func.count(User.id))) or 0
    except Exception:
        total_customers = 0

    idem_key = f"new_customer:{user.telegram_user_id}"
    payload: dict[str, Any] = {
        "user_id": user.id,
        "telegram_user_id": user.telegram_user_id,
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "language_code": user.language_code,
        "registered_at": user.registered_at.isoformat() if user.registered_at else None,
        "total_customers": total_customers,
    }

    try:
        with db.begin_nested():
            delivery = NotificationDelivery(
                notification_type=NOTIFICATION_TYPE_NEW_CUSTOMER,
                channel=CUSTOMER_NOTIFICATION_CHANNEL,
                recipient=str(chat_id),
                message_thread_id=cfg.topic_thread_id,
                idempotency_key=idem_key,
                payload=payload,
                status="PENDING",
            )
            db.add(delivery)
            db.flush()
            log_event(
                logger,
                "NEW_CUSTOMER_NOTIFICATION_ENQUEUED",
                telegram_user_id=user.telegram_user_id,
            )
            return delivery
    except IntegrityError:
        log_event(
            logger,
            "NEW_CUSTOMER_NOTIFICATION_SKIPPED_DUPLICATE",
            telegram_user_id=user.telegram_user_id,
        )
        return None


# ---------------------------------------------------------------------------
# Message formatting & Helpers
# ---------------------------------------------------------------------------

def _is_thread_error(exc: Exception) -> bool:
    """Return True if Telegram rejected sendMessage due to an invalid message_thread_id."""
    err_str = str(exc).lower()
    thread_keywords = (
        "message thread not found",
        "thread not found",
        "message_thread_id",
        "topic not found",
        "topic_deleted",
        "topic deleted",
        "topic_closed",
        "topic closed",
        "chat is not a forum",
        "not a forum",
        "forum is not enabled",
    )
    return any(kw in err_str for kw in thread_keywords)


def format_new_customer_notification(payload: dict[str, Any]) -> str:
    """Build the HTML Telegram message for a newly registered customer.

    Safely handles missing fields, long inputs, and special characters.
    """
    e = html.escape
    first_name = (payload.get("first_name") or "").strip()[:64]
    last_name = (payload.get("last_name") or "").strip()[:64]
    name_parts = [p for p in (first_name, last_name) if p]
    raw_name = " ".join(name_parts) if name_parts else "N/A"
    full_name = e(raw_name)

    username = (payload.get("username") or "").strip()
    username_str = f"@{e(username[:64])}" if username else "N/A"

    tg_id = e(str(payload.get("telegram_user_id") or "N/A")[:32])
    lang = e(str(payload.get("language_code") or "N/A")[:10])

    reg_raw = payload.get("registered_at")
    if reg_raw:
        try:
            reg_dt = datetime.fromisoformat(reg_raw)
            registered_str = reg_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            registered_str = e(str(reg_raw)[:50])
    else:
        registered_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    total_customers = payload.get("total_customers")
    if total_customers is not None:
        try:
            total_customers_val = int(total_customers)
            total_customers_str = f"{total_customers_val:,}"
        except (ValueError, TypeError):
            total_customers_str = e(str(total_customers)[:20])
    else:
        total_customers_str = "N/A"

    return (
        "👤 <b>New Customer Registered</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Customer:</b>     {full_name}\n"
        f"<b>Username:</b>     {username_str}\n"
        f"<b>Telegram ID:</b> <code>{tg_id}</code>\n"
        f"<b>Language:</b>    {lang}\n"
        f"<b>Joined:</b>      {registered_str}\n"
        f"<b>Total Customers:</b> {total_customers_str}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )


# ---------------------------------------------------------------------------
# Delivery Worker (called from jobs.py)
# ---------------------------------------------------------------------------

async def deliver_pending_customer_notifications(
    db: Session,
    support_client: "SupportTelegramClient",
    settings: "Settings",
) -> int:
    """Deliver all eligible PENDING/FAILED/stale-SENDING customer notifications.

    Returns the count of successfully delivered notifications.
    """
    settings_svc = CustomerNotificationSettingsService(db)
    cfg = settings_svc.get_settings()
    if not cfg.new_customer_enabled:
        # If disabled, mark stale pending customer notifications older than 24h as SKIPPED
        stale_pending_cutoff = datetime.now(UTC) - timedelta(hours=24)
        db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_NEW_CUSTOMER,
                NotificationDelivery.channel == CUSTOMER_NOTIFICATION_CHANNEL,
                NotificationDelivery.status == "PENDING",
                NotificationDelivery.created_at < stale_pending_cutoff,
            )
            .values(
                status="SKIPPED",
                last_error="Skipped: customer notifications disabled for >24h",
            )
        )
        db.commit()
        return 0

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        return 0

    # Ensure topic exists if chat is a supergroup
    thread_id = cfg.topic_thread_id
    if not thread_id and chat_id < 0:
        # Try auto-creating topic once
        thread_id = settings_svc.sync_or_create_topic(support_client, chat_id)

    # Fallback to general topic if forum topic creation wasn't possible
    if not thread_id and chat_id < 0:
        thread_id = settings.support_general_thread_id or None

    stale_threshold = datetime.now(UTC) - timedelta(seconds=120)

    # Fetch candidate delivery IDs
    candidate_ids: list[int] = list(
        db.scalars(
            select(NotificationDelivery.id).where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_NEW_CUSTOMER,
                NotificationDelivery.channel == CUSTOMER_NOTIFICATION_CHANNEL,
                NotificationDelivery.idempotency_key.isnot(None),
                or_(
                    and_(
                        NotificationDelivery.status == "PENDING",
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "FAILED",
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                ),
            )
        )
    )

    if not candidate_ids:
        return 0

    delivered_count = 0
    now = datetime.now(UTC)

    for delivery_id in candidate_ids:
        try:
            # Atomic claim
            claimed = db.execute(
                update(NotificationDelivery)
                .where(
                    NotificationDelivery.id == delivery_id,
                    or_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        and_(
                            NotificationDelivery.status == "SENDING",
                            NotificationDelivery.sending_started_at < stale_threshold,
                        ),
                    ),
                )
                .values(
                    status="SENDING",
                    sending_started_at=now,
                    attempts=NotificationDelivery.attempts + 1,
                )
            )
            db.commit()

            if claimed.rowcount == 0:
                continue

            delivery = db.get(NotificationDelivery, delivery_id)
            if not delivery:
                continue

            payload = delivery.payload or {}
            if payload.get("total_customers") is None:
                try:
                    payload = dict(payload)
                    payload["total_customers"] = db.scalar(select(func.count(User.id))) or 0
                except Exception:
                    pass
            text = format_new_customer_notification(payload)

            # Target thread for supergroups
            target_thread = thread_id if chat_id < 0 else None

            try:
                try:
                    res = await asyncio.to_thread(
                        support_client.send_message,
                        chat_id=chat_id,
                        text=text,
                        parse_mode="HTML",
                        message_thread_id=target_thread,
                    )
                except Exception as send_exc:
                    if target_thread is not None and _is_thread_error(send_exc):
                        log_event(
                            logger,
                            "CUSTOMER_NOTIFICATION_THREAD_FALLBACK",
                            delivery_id=delivery_id,
                            chat_id=chat_id,
                            original_thread_id=target_thread,
                            error=str(send_exc)[:200],
                        )
                        # Topic is deleted or invalid in Telegram — clear stored topic_thread_id to self-heal
                        cfg_reload = settings_svc.get_settings()
                        if cfg_reload.topic_thread_id == target_thread:
                            cfg_reload.topic_thread_id = None
                            db.commit()

                        target_thread = None
                        res = await asyncio.to_thread(
                            support_client.send_message,
                            chat_id=chat_id,
                            text=text,
                            parse_mode="HTML",
                            message_thread_id=None,
                        )
                    else:
                        raise send_exc

                msg_id = res.get("message_id") if isinstance(res, dict) else None

                delivery.status = "SENT"
                delivery.sent_at = datetime.now(UTC)
                delivery.telegram_message_id = msg_id
                delivery.message_thread_id = target_thread
                delivery.last_error = None
                db.commit()
                delivered_count += 1

                log_event(
                    logger,
                    "CUSTOMER_NOTIFICATION_DELIVERED",
                    delivery_id=delivery_id,
                    chat_id=chat_id,
                    thread_id=target_thread,
                    telegram_message_id=msg_id,
                )
            except Exception as exc:
                error_msg = str(exc)[:500]
                logger.warning(
                    "customer_notification_delivery_failed: delivery_id=%s exc=%s",
                    delivery_id,
                    error_msg,
                )
                delivery.status = "FAILED"
                delivery.last_error = error_msg
                db.commit()

        except Exception:
            logger.exception("customer_notification_loop_error: delivery_id=%s", delivery_id)

    return delivered_count
