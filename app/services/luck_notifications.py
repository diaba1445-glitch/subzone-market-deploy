"""app/services/luck_notifications.py

Outbox notification enqueue and background delivery worker for Luck Event wins.
Wallet Economy v2.7 — Phase 4.

Key Invariants:
1. Enqueue runs strictly inside the caller's financial transaction in a SAVEPOINT (db.begin_nested()).
2. Tightened IntegrityError discrimination: only uq_notification_idempotency_key uniqueness collisions
   are absorbed as idempotent replays; unrelated IntegrityErrors are re-raised immediately.
3. Does not call external Telegram APIs during enqueue.
4. Background delivery worker is idempotent, atomic via conditional UPDATE rowcount guard,
   and recovers stale SENDING records after configurable stale timeout (default 120s).
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import LuckAttemptNotificationSettings, LuckEventAttempt, NotificationDelivery, User

if TYPE_CHECKING:
    from ..config import Settings

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE_LUCK_WIN = "LUCK_EVENT_WIN"
NOTIFICATION_TYPE_LUCK_LOSS = "LUCK_EVENT_LOSS"
NOTIFICATION_TYPE_LUCK_ATTEMPT = "LUCK_EVENT_ATTEMPT"
MAX_DELIVERY_ATTEMPTS = 5
LUCK_NOTIFICATION_STALE_SECONDS_DEFAULT = 120

LUCK_ATTEMPT_NOTIFICATION_CHANNEL = "telegram_luck_attempt"
DEFAULT_LUCK_ATTEMPT_TOPIC_NAME = "🎲 Luck Event Attempts"
DEFAULT_LUCK_ATTEMPT_TOPIC_COLOR = 0xCB86DB  # Purple


def _is_notification_idempotency_violation(exc: IntegrityError) -> bool:
    """Determine whether an IntegrityError specifically stems from uq_notification_idempotency_key.

    Inspects the underlying driver error for PostgreSQL SQLSTATE 23505 (unique_violation)
    and constraint_name == 'uq_notification_idempotency_key'.
    Supports SQLite test environments via 'notification_deliveries.idempotency_key' check.
    """
    CONSTRAINT_NAME = "uq_notification_idempotency_key"
    SQLITE_COLUMN_TARGET = "notification_deliveries.idempotency_key"
    PG_UNIQUE_VIOLATION = "23505"
    orig = getattr(exc, "orig", None)
    if orig is None:
        exc_str = str(exc)
        return CONSTRAINT_NAME in exc_str or SQLITE_COLUMN_TARGET in exc_str
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode is not None:
        if str(pgcode) != PG_UNIQUE_VIOLATION:
            return False
        diag = getattr(orig, "diag", None)
        if diag is not None:
            constraint_name = getattr(diag, "constraint_name", None)
            if constraint_name == CONSTRAINT_NAME:
                return True
    orig_str = str(orig)
    return CONSTRAINT_NAME in orig_str or SQLITE_COLUMN_TARGET in orig_str


def enqueue_luck_win_notification(
    db: Session,
    attempt: LuckEventAttempt,
    customer: User,
    settings: Any = None,
) -> NotificationDelivery | None:
    """Enqueue a winning notification in the outbox inside the active financial transaction.

    MUST be called inside the active SQLAlchemy Session/transaction of POST /play.
    Does NOT commit. Does NOT call Telegram API.

    Uses a SAVEPOINT (db.begin_nested()) with strict constraint discrimination:
    only uq_notification_idempotency_key uniqueness collisions are absorbed.
    Unrelated IntegrityErrors are re-raised immediately.
    """
    if not customer.telegram_user_id:
        logger.info(
            "luck_win_notification_skipped_no_telegram_id: customer_id=%s attempt_id=%s",
            customer.id,
            attempt.attempt_id,
        )
        return None

    idempotency_key = f"luck_win:{attempt.attempt_id}"
    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type=NOTIFICATION_TYPE_LUCK_WIN,
            idempotency_key=idempotency_key,
            order_id=None,
            channel="telegram",
            recipient=str(customer.telegram_user_id),
            status="PENDING",
            payload={
                "attempt_id": attempt.attempt_id,
                "event_id": attempt.event_id,
                "prize_amount": str(attempt.prize_credited),
                "currency": attempt.currency,
            },
        )
        db.add(delivery)
        db.flush()  # force constraint evaluation inside savepoint
        sp.commit()
        return delivery
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info("luck_win_notification_already_enqueued: attempt_id=%s", attempt.attempt_id)
            return None
        logger.error(
            "luck_win_notification_unexpected_integrity_error: attempt_id=%s exc=%s",
            attempt.attempt_id,
            exc,
        )
        raise


def enqueue_luck_loss_notification(
    db: Session,
    attempt: "LuckEventAttempt",
    customer: "User",
    settings: Any = None,
) -> "NotificationDelivery | None":
    """Enqueue a loss notification in the outbox inside the active financial transaction.

    MUST be called inside the active SQLAlchemy Session/transaction of POST /play.
    Does NOT commit. Does NOT call Telegram API.
    Uses a SAVEPOINT with strict constraint discrimination.
    """
    if not customer.telegram_user_id:
        return None

    idempotency_key = f"luck_loss:{attempt.attempt_id}"
    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type=NOTIFICATION_TYPE_LUCK_LOSS,
            idempotency_key=idempotency_key,
            order_id=None,
            channel="telegram",
            recipient=str(customer.telegram_user_id),
            status="PENDING",
            payload={
                "attempt_id": attempt.attempt_id,
                "event_id": attempt.event_id,
                "tickets_burned": attempt.tickets_burned,
                "currency": attempt.currency,
            },
        )
        db.add(delivery)
        db.flush()
        sp.commit()
        return delivery
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info("luck_loss_notification_already_enqueued: attempt_id=%s", attempt.attempt_id)
            return None
        logger.error(
            "luck_loss_notification_unexpected_integrity_error: attempt_id=%s exc=%s",
            attempt.attempt_id,
            exc,
        )
        raise


async def deliver_pending_luck_notifications(
    db: Session,
    sender: Any,
    settings: Any,
) -> int:
    """Deliver pending LUCK_EVENT_WIN and LUCK_EVENT_LOSS notifications via Telegram outbox worker."""
    if sender is None:
        return 0

    now = datetime.now(UTC)
    stale_seconds = getattr(settings, "purchase_notification_sending_stale_seconds", LUCK_NOTIFICATION_STALE_SECONDS_DEFAULT)
    stale_threshold = now - timedelta(seconds=stale_seconds)

    candidate_ids = list(
        db.scalars(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.notification_type.in_(
                    [NOTIFICATION_TYPE_LUCK_WIN, NOTIFICATION_TYPE_LUCK_LOSS]
                ),
                NotificationDelivery.channel == "telegram",
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                ),
            )
            .limit(50)
        )
    )

    if not candidate_ids:
        return 0

    delivered_count = 0
    for delivery_id in candidate_ids:
        claim_result = db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.id == delivery_id,
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                ),
            )
            .values(
                status="SENDING",
                sending_started_at=now,
                attempts=NotificationDelivery.attempts + 1,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()

        if claim_result.rowcount == 0:
            continue

        delivery = db.get(NotificationDelivery, delivery_id)
        if not delivery:
            continue

        try:
            recipient_id = int(delivery.recipient)
            payload = delivery.payload or {}
            currency = html.escape(str(payload.get("currency") or "EGP"))

            if delivery.notification_type == NOTIFICATION_TYPE_LUCK_WIN:
                prize_amount = html.escape(str(payload.get("prize_amount") or "0.00"))
                message_text = (
                    f"🎉 <b>تهانينا! لقد فزت في سحب الحظ! / Congratulations! You won in the Lucky Draw!</b>\n\n"
                    f"🎁 <b>قيمة الجائزة / Prize Amount:</b> {prize_amount} {currency}\n"
                    f"💰 تمت إضافة المبلغ مباشرة إلى محفظتك في متجر سب زون.\n"
                    f"The amount has been credited directly to your Subzone wallet.\n\n"
                    f"استمتع بالتسوق معنا! / Enjoy shopping with us! ✨"
                )
            else:  # LUCK_EVENT_LOSS
                tickets_burned = html.escape(str(payload.get("tickets_burned") or "0"))
                message_text = (
                    f"🎲 <b>حظ أوفر في المرة القادمة! / Better luck next time!</b>\n\n"
                    f"🎟️ <b>التذاكر المستخدمة / Tickets used:</b> {tickets_burned}\n"
                    f"استمر في التسوق لكسب المزيد من التذاكر وحاول مرة أخرى!\n"
                    f"Keep shopping to earn more tickets and try again! 🛍️"
                )

            await asyncio.to_thread(
                sender.send_message,
                recipient_id,
                message_text,
            )

            db.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == delivery_id)
                .values(status="SENT", sent_at=datetime.now(UTC), last_error=None)
            )
            db.commit()
            delivered_count += 1
        except Exception as exc:
            logger.warning(
                "luck_notification_delivery_failed: delivery_id=%s exc=%s",
                delivery_id,
                exc,
            )
            db.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == delivery_id)
                .values(status="FAILED", last_error=str(exc)[:500])
            )
            db.commit()

    return delivered_count


# ---------------------------------------------------------------------------
# Luck Attempt Notification Settings Service
# ---------------------------------------------------------------------------

class LuckAttemptNotificationSettingsService:
    """Manages the LuckAttemptNotificationSettings singleton record.

    Follows the same lazy-initialize pattern as CustomerNotificationSettingsService.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_settings(self) -> LuckAttemptNotificationSettings:
        """Fetch or initialize the singleton settings row."""
        from sqlalchemy.exc import IntegrityError as _IntegrityError

        row = self.db.get(
            LuckAttemptNotificationSettings,
            LuckAttemptNotificationSettings.SINGLETON_ID,
        )
        if row is None:
            row = LuckAttemptNotificationSettings(
                id=LuckAttemptNotificationSettings.SINGLETON_ID,
                enabled=True,
                topic_thread_id=None,
                topic_name=DEFAULT_LUCK_ATTEMPT_TOPIC_NAME,
                updated_at=datetime.now(UTC),
                updated_by="system",
            )
            self.db.add(row)
            try:
                self.db.commit()
            except _IntegrityError:
                self.db.rollback()
                row = self.db.get(
                    LuckAttemptNotificationSettings,
                    LuckAttemptNotificationSettings.SINGLETON_ID,
                )
        elif row.topic_name == "Luck Event Attempts":
            # Auto-upgrade legacy default without emoji
            row.topic_name = DEFAULT_LUCK_ATTEMPT_TOPIC_NAME
            self.db.commit()
        return row

    def update_settings(
        self,
        enabled: bool | None = None,
        topic_thread_id: int | None = None,
        topic_name: str | None = None,
        updated_by: str = "system",
    ) -> LuckAttemptNotificationSettings:
        """Update toggle or topic configuration."""
        row = self.get_settings()
        if enabled is not None:
            row.enabled = enabled
        if topic_thread_id is not None:
            row.topic_thread_id = topic_thread_id if topic_thread_id > 0 else None
        if topic_name is not None and topic_name.strip():
            row.topic_name = topic_name.strip()[:128]
        row.updated_at = datetime.now(UTC)
        row.updated_by = updated_by
        self.db.commit()
        self.db.refresh(row)
        return row

    def sync_or_create_topic(
        self,
        support_client: Any,
        chat_id: int,
        updated_by: str = "system",
    ) -> int | None:
        """Ensure the Forum Topic exists in the Telegram supergroup."""
        try:
            bind = self.db.get_bind()
            if bind and getattr(bind.dialect, "name", "") != "sqlite":
                stmt = (
                    select(LuckAttemptNotificationSettings)
                    .where(LuckAttemptNotificationSettings.id == LuckAttemptNotificationSettings.SINGLETON_ID)
                    .with_for_update()
                )
            else:
                stmt = (
                    select(LuckAttemptNotificationSettings)
                    .where(LuckAttemptNotificationSettings.id == LuckAttemptNotificationSettings.SINGLETON_ID)
                )
            settings = self.db.scalar(stmt)
        except Exception:
            settings = self.get_settings()

        if settings is None:
            settings = self.get_settings()

        if settings.topic_thread_id:
            return settings.topic_thread_id

        topic_name = settings.topic_name or DEFAULT_LUCK_ATTEMPT_TOPIC_NAME
        try:
            res = support_client.create_forum_topic(
                chat_id=chat_id,
                name=topic_name,
                icon_color=DEFAULT_LUCK_ATTEMPT_TOPIC_COLOR,
            )
            thread_id = res.get("message_thread_id") if isinstance(res, dict) else None
            if thread_id:
                settings.topic_thread_id = int(thread_id)
                settings.updated_at = datetime.now(UTC)
                settings.updated_by = updated_by
                self.db.commit()
                logger.info(
                    "luck_attempt_notification_topic_created: chat_id=%s thread_id=%s name=%s",
                    chat_id, thread_id, topic_name,
                )
                return int(thread_id)
        except Exception as exc:
            logger.warning(
                "luck_attempt_notification_topic_create_failed: chat_id=%s exc=%s",
                chat_id, exc,
            )
        return None


# ---------------------------------------------------------------------------
# Luck Attempt Notification — Enqueue (SAVEPOINT-isolated)
# ---------------------------------------------------------------------------

def enqueue_luck_attempt_notification(
    db: Session,
    attempt: LuckEventAttempt,
    customer: User,
    settings: "Settings | None" = None,
) -> NotificationDelivery | None:
    """Insert a PENDING NotificationDelivery row for a per-play luck event attempt.

    Idempotency key: luck_attempt:{attempt.attempt_id}
    LuckEventAttempt.attempt_id is a UUIDv4 globally unique per real attempt.

    MUST be called inside the active DB transaction. Does NOT commit. Does NOT call Telegram.
    Uses db.begin_nested() (SAVEPOINT) to isolate IntegrityError from the luck transaction.
    """
    if settings is None:
        return None

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        return None

    # Respect the attempt on/off toggle
    notif_settings = LuckAttemptNotificationSettingsService(db).get_settings()
    if not notif_settings.enabled:
        logger.info(
            "luck_attempt_notification_skipped_disabled: attempt_id=%s",
            attempt.attempt_id,
        )
        return None

    thread_id = notif_settings.topic_thread_id or None
    if chat_id > 0:
        thread_id = None  # Private chat — no threads

    # Build player identity string
    tg_id = getattr(customer, "telegram_user_id", None)
    username = getattr(customer, "username", None)
    player_str = f"@{username} (ID: {tg_id})" if username else f"No username (ID: {tg_id})"

    # Build payload
    result_str = "WIN" if attempt.is_win else "LOSS"
    prize_amount = str(attempt.prize_credited) if attempt.is_win else None
    currency = attempt.currency

    # Resolve event name via relationship if loaded, else fallback
    event_name = "N/A"
    try:
        if attempt.event:
            event_name = attempt.event.name or "N/A"
    except Exception:
        pass

    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    idem_key = f"luck_attempt:{attempt.attempt_id}"

    payload = {
        "attempt_id": attempt.attempt_id,
        "event_id": attempt.event_id,
        "event_name": event_name,
        "player_str": player_str,
        "tickets_burned": attempt.tickets_burned,
        "result": result_str,
        "prize_amount": prize_amount,
        "currency": currency,
        "event_time": now_str,
    }

    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type=NOTIFICATION_TYPE_LUCK_ATTEMPT,
            idempotency_key=idem_key,
            order_id=None,
            channel=LUCK_ATTEMPT_NOTIFICATION_CHANNEL,
            recipient=str(chat_id),
            message_thread_id=thread_id,
            status="PENDING",
            payload=payload,
        )
        db.add(delivery)
        db.flush()
        sp.commit()
        logger.info(
            "luck_attempt_notification_enqueued: attempt_id=%s result=%s",
            attempt.attempt_id, result_str,
        )
        return delivery
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info(
                "luck_attempt_notification_already_enqueued: attempt_id=%s",
                attempt.attempt_id,
            )
            return None
        logger.error(
            "luck_attempt_notification_unexpected_integrity_error: attempt_id=%s exc=%s",
            attempt.attempt_id, exc,
        )
        raise


# ---------------------------------------------------------------------------
# Formatter for LUCK_EVENT_ATTEMPT delivery worker
# ---------------------------------------------------------------------------

def format_luck_attempt_notification(delivery: NotificationDelivery) -> str:
    """Format a concise luck event attempt admin notification."""
    e = html.escape
    payload = delivery.payload or {}

    event_name = e(str(payload.get("event_name") or "Luck Event"))
    player_str = e(str(payload.get("player_str") or "Unknown"))
    tickets_burned = e(str(payload.get("tickets_burned") or "?"))
    result = str(payload.get("result") or "").upper()
    prize_amount = payload.get("prize_amount")
    currency = e(str(payload.get("currency") or ""))
    event_time = e(str(payload.get("event_time") or ""))

    if result == "WIN" and prize_amount:
        result_display = f"WIN \U0001f3c6 ({e(str(prize_amount))} {currency})"
    elif result == "WIN":
        result_display = "WIN \U0001f3c6"
    else:
        result_display = "LOSS \u274c"

    text = (
        f"\U0001f3b2 <b>Luck Arena Attempt</b>\n\n"
        f"Event: <b>{event_name}</b>\n"
        f"Player: {player_str}\n"
        f"Tickets used: {tickets_burned} \u2192 {result_display}"
    )
    if event_time:
        text += f"\nTime: {event_time}"
    return text


# ---------------------------------------------------------------------------
# Luck Attempt Notification Delivery Worker
# ---------------------------------------------------------------------------

async def deliver_pending_luck_attempt_notifications(
    db: Session,
    support_client: Any,
    settings: Any,
) -> int:
    """Deliver pending LUCK_EVENT_ATTEMPT notifications via the outbox worker.

    Ensures the dedicated Forum Topic (default: '🎲 Luck Event Attempts') exists in the
    Telegram supergroup before delivering. If topic_thread_id is missing, it is automatically
    created via support_client.create_forum_topic().
    """
    if support_client is None or settings is None:
        return 0

    settings_svc = LuckAttemptNotificationSettingsService(db)
    cfg = settings_svc.get_settings()
    if not cfg.enabled:
        stale_pending_cutoff = datetime.now(UTC) - timedelta(hours=24)
        db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_LUCK_ATTEMPT,
                NotificationDelivery.status == "PENDING",
                NotificationDelivery.created_at < stale_pending_cutoff,
            )
            .values(
                status="SKIPPED",
                last_error="Skipped: luck attempt notifications disabled for >24h",
            )
        )
        db.commit()
        return 0

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        return 0

    import asyncio as _asyncio

    # Ensure topic exists if chat is a supergroup
    thread_id = cfg.topic_thread_id
    if not thread_id and chat_id < 0:
        thread_id = await _asyncio.to_thread(settings_svc.sync_or_create_topic, support_client, chat_id)

    now = datetime.now(UTC)
    stale_seconds = getattr(settings, "purchase_notification_sending_stale_seconds", LUCK_NOTIFICATION_STALE_SECONDS_DEFAULT)
    stale_threshold = now - timedelta(seconds=stale_seconds)

    candidate_ids = list(
        db.scalars(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_LUCK_ATTEMPT,
                NotificationDelivery.channel.in_([LUCK_ATTEMPT_NOTIFICATION_CHANNEL, "telegram_group"]),
                NotificationDelivery.idempotency_key.isnot(None),
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                ),
            )
            .limit(50)
        )
    )

    if not candidate_ids:
        return 0

    delivered_count = 0
    for delivery_id in candidate_ids:
        claim_result = db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.id == delivery_id,
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
                    ),
                ),
            )
            .values(
                status="SENDING",
                sending_started_at=now,
                attempts=NotificationDelivery.attempts + 1,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()

        if claim_result.rowcount == 0:
            continue

        delivery = db.get(NotificationDelivery, delivery_id)
        if not delivery:
            continue

        try:
            text = format_luck_attempt_notification(delivery)
            target_thread = thread_id if chat_id < 0 else None

            try:
                result_msg = await _asyncio.to_thread(
                    support_client.send_message,
                    chat_id,
                    text,
                    parse_mode="HTML",
                    message_thread_id=target_thread,
                )
            except Exception as send_exc:
                # Thread not found — retry without thread_id
                err_lower = str(send_exc).lower()
                thread_keywords = (
                    "message thread not found", "thread not found",
                    "topic not found", "topic_deleted", "chat is not a forum",
                )
                if target_thread is not None and any(kw in err_lower for kw in thread_keywords):
                    cfg_reload = settings_svc.get_settings()
                    if cfg_reload.topic_thread_id == target_thread:
                        cfg_reload.topic_thread_id = None
                        db.commit()
                    target_thread = None
                    result_msg = await _asyncio.to_thread(
                        support_client.send_message,
                        chat_id,
                        text,
                        parse_mode="HTML",
                        message_thread_id=None,
                    )
                else:
                    raise send_exc

            msg_id = (result_msg or {}).get("message_id")
            db.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == delivery_id)
                .values(
                    status="SENT",
                    sent_at=datetime.now(UTC),
                    message_thread_id=target_thread,
                    telegram_message_id=msg_id,
                    last_error=None,
                )
            )
            db.commit()
            delivered_count += 1
        except Exception as exc:
            logger.warning(
                "luck_attempt_notification_delivery_failed: delivery_id=%s exc=%s",
                delivery_id, exc,
            )
            db.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == delivery_id)
                .values(status="FAILED", last_error=str(exc)[:500])
            )
            db.commit()

    return delivered_count
