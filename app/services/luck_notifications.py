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
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import LuckEventAttempt, NotificationDelivery, User

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE_LUCK_WIN = "LUCK_EVENT_WIN"
NOTIFICATION_TYPE_LUCK_LOSS = "LUCK_EVENT_LOSS"
MAX_DELIVERY_ATTEMPTS = 5
LUCK_NOTIFICATION_STALE_SECONDS_DEFAULT = 120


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
