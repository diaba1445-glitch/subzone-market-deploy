"""app/services/withdrawal_notifications.py

Transactional outbox helpers for Customer EGP Wallet Withdrawals and Admin Governance.
Wallet Economy v2.7 — Phase 7B:
  - Enqueues customer lifecycle notifications (REQUESTED, APPROVED, REJECTED, CANCELLED, PAID, FAILED)
  - Enqueues high-value withdrawal alerts for operations team (>= 3,000.00 EGP)
  - Strict nested savepoint isolation: absorbs uq_notification_idempotency_key uniqueness collisions only
  - Re-raises all unexpected IntegrityErrors to preserve outer caller transaction integrity
  - Zero Telegram external calls in request path; outbox worker delivers asynchronously
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import html
import logging
import re
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import NotificationDelivery, User, WithdrawalRequest

logger = logging.getLogger(__name__)

# Canonical Notification Types
NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED = "WITHDRAWAL_REQUESTED"
NOTIFICATION_TYPE_WITHDRAWAL_APPROVED = "WITHDRAWAL_APPROVED"
NOTIFICATION_TYPE_WITHDRAWAL_REJECTED = "WITHDRAWAL_REJECTED"
NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED = "WITHDRAWAL_CANCELLED"
NOTIFICATION_TYPE_WITHDRAWAL_PAID = "WITHDRAWAL_PAID"
NOTIFICATION_TYPE_WITHDRAWAL_FAILED = "WITHDRAWAL_FAILED"
NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT = "WITHDRAWAL_HIGH_VALUE_ALERT"

MAX_DELIVERY_ATTEMPTS = 5
WITHDRAWAL_NOTIFICATION_STALE_SECONDS_DEFAULT = 300
HIGH_VALUE_THRESHOLD = Decimal("3000.00")

NOTIFICATION_TYPES_WITHDRAWAL_CUSTOMER = frozenset({
    NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
    NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
    NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
    NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED,
    NOTIFICATION_TYPE_WITHDRAWAL_PAID,
    NOTIFICATION_TYPE_WITHDRAWAL_FAILED,
})

NOTIFICATION_TYPES_WITHDRAWAL_ALL = frozenset({
    *NOTIFICATION_TYPES_WITHDRAWAL_CUSTOMER,
    NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT,
})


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


def enqueue_withdrawal_notification(
    db: Session,
    withdrawal: WithdrawalRequest,
    event_type: str,
    customer: User | None = None,
) -> NotificationDelivery | None:
    """Enqueue a customer-facing withdrawal lifecycle notification in the outbox.

    MUST be called inside the caller's active database transaction.
    Does NOT commit. Does NOT call external Telegram APIs.
    Uses a nested SAVEPOINT to safely absorb duplicate idempotency key collisions.
    """
    if customer is None:
        customer = db.get(User, withdrawal.customer_id)
    if not customer or not customer.telegram_user_id:
        logger.info(
            "withdrawal_notification_skipped_no_telegram_id: customer_id=%s withdrawal_id=%s event=%s",
            withdrawal.customer_id,
            withdrawal.id,
            event_type,
        )
        return None

    idempotency_key = f"withdrawal:{withdrawal.id}:{event_type}"
    payload: dict[str, Any] = {
        "withdrawal_id": withdrawal.id,
        "internal_id": withdrawal.internal_withdrawal_id,
        "customer_id": withdrawal.customer_id,
        "amount": str(withdrawal.amount),
        "currency": withdrawal.currency,
        "destination_type": withdrawal.destination_type,
        "destination_account_masked": withdrawal.masked_destination_account,
        "status": withdrawal.status,
    }
    if withdrawal.admin_notes:
        payload["admin_notes"] = withdrawal.admin_notes
    if withdrawal.failure_reason:
        payload["failure_reason"] = withdrawal.failure_reason
    if withdrawal.external_payout_reference:
        payload["external_payout_reference"] = withdrawal.external_payout_reference

    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type=event_type,
            idempotency_key=idempotency_key,
            order_id=None,
            channel="telegram",
            recipient=str(customer.telegram_user_id),
            status="PENDING",
            payload=payload,
        )
        db.add(delivery)
        db.flush()
        return delivery
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info("withdrawal_notification_already_enqueued: key=%s", idempotency_key)
            return None
        logger.error(
            "withdrawal_notification_unexpected_integrity_error: key=%s exc=%s",
            idempotency_key,
            exc,
        )
        raise


def enqueue_high_value_withdrawal_alert(
    db: Session,
    withdrawal: WithdrawalRequest,
    settings: Any = None,
) -> NotificationDelivery | None:
    """Enqueue an operational alert for high-value withdrawals (>= EGP 3,000.00).

    Targeted at the support/operations group chat.
    Uses nested savepoint to isolate idempotency key collision.
    """
    if withdrawal.amount < HIGH_VALUE_THRESHOLD:
        return None

    if settings is None:
        settings = get_settings()

    group_chat_id = settings.effective_support_group_chat_id()
    if not group_chat_id:
        logger.info(
            "withdrawal_high_value_alert_skipped_no_chat_id: withdrawal_id=%s amount=%s",
            withdrawal.id,
            withdrawal.amount,
        )
        return None

    idempotency_key = f"withdrawal:{withdrawal.id}:HIGH_VALUE_ALERT"
    payload: dict[str, Any] = {
        "withdrawal_id": withdrawal.id,
        "internal_id": withdrawal.internal_withdrawal_id,
        "customer_id": withdrawal.customer_id,
        "amount": str(withdrawal.amount),
        "currency": withdrawal.currency,
        "destination_type": withdrawal.destination_type,
        "destination_account_masked": withdrawal.masked_destination_account,
        "status": withdrawal.status,
    }

    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type=NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT,
            idempotency_key=idempotency_key,
            order_id=None,
            channel="telegram",
            recipient=str(group_chat_id),
            message_thread_id=settings.support_general_thread_id,
            status="PENDING",
            payload=payload,
        )
        db.add(delivery)
        db.flush()
        return delivery
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info("withdrawal_high_value_alert_already_enqueued: key=%s", idempotency_key)
            return None
        logger.error(
            "withdrawal_high_value_alert_unexpected_integrity_error: key=%s exc=%s",
            idempotency_key,
            exc,
        )
        raise


def _classify_telegram_error(exc: Exception) -> tuple[bool, int]:
    """Classify a Telegram delivery error into (is_permanent, retry_after_seconds).

    - is_permanent=True: 403 (blocked/kicked/deactivated), 400 (chat/user not found)
      Worker sets attempts=MAX_DELIVERY_ATTEMPTS to stop further retries.
    - retry_after > 0: 429 Too Many Requests.
    - Otherwise: transient / retryable network or 5xx error.
    """
    err_str = str(exc).lower()

    # Rate limiting (429)
    if "429" in err_str or "too many requests" in err_str:
        m = re.search(r"retry[\s\-_]*after\D*(\d+)", err_str)
        retry_after = int(m.group(1)) if m else 5
        return False, retry_after

    # Permanent terminal client errors (403 Forbidden)
    if (
        "403" in err_str
        or "bot was blocked" in err_str
        or "user is deactivated" in err_str
        or "bot was kicked" in err_str
        or "chat_admin_required" in err_str
    ):
        return True, 0

    # Permanent bad request (400)
    if "400" in err_str and (
        "chat not found" in err_str
        or "user not found" in err_str
        or "peer_id_invalid" in err_str
    ):
        return True, 0

    return False, 0


def _format_customer_withdrawal_message(event_type: str, payload: dict[str, Any]) -> str:
    """Format bilingual Arabic/English customer-facing withdrawal notifications."""
    e = html.escape
    amount = e(str(payload.get("amount", "0.00")))
    currency = e(str(payload.get("currency", "EGP")))
    dest_type = e(str(payload.get("destination_type", "Wallet")))
    dest_masked = e(str(payload.get("destination_account_masked", "—")))
    internal_id = e(str(payload.get("internal_id", "")))

    if event_type == NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED:
        return (
            f"📥 <b>تم استلام طلب السحب بنجاح</b>\n"
            f"<b>Withdrawal Request Received</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"🏦 <b>الوجهة / Destination:</b> {dest_type} ({dest_masked})\n"
            f"📊 <b>الحالة / Status:</b> قيد المراجعة / Under Review\n\n"
            f"سيتم مراجعة طلبك وتحويل المبلغ في أقرب وقت. ✨"
        )
    elif event_type == NOTIFICATION_TYPE_WITHDRAWAL_APPROVED:
        return (
            f"✅ <b>تمت الموافقة على طلب السحب</b>\n"
            f"<b>Withdrawal Approved</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"🏦 <b>الوجهة / Destination:</b> {dest_type} ({dest_masked})\n"
            f"📊 <b>الحالة / Status:</b> جاري التحويل / In Processing\n\n"
            f"يتم الآن تجهيز عملية التحويل إلى حسابك. ⏳"
        )
    elif event_type == NOTIFICATION_TYPE_WITHDRAWAL_PAID:
        return (
            f"🎉 <b>تم تحويل المبلغ بنجاح!</b>\n"
            f"<b>Withdrawal Completed & Paid</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"🏦 <b>الوجهة / Destination:</b> {dest_type} ({dest_masked})\n"
            f"📊 <b>الحالة / Status:</b> مكتمل / Paid\n\n"
            f"تم إرسال المبلغ إلى وجهتك المحددة. نشكرك على ثقتك بنا! 🚀"
        )
    elif event_type == NOTIFICATION_TYPE_WITHDRAWAL_REJECTED:
        return (
            f"❌ <b>تم رفض طلب السحب</b>\n"
            f"<b>Withdrawal Request Rejected</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"🏦 <b>الوجهة / Destination:</b> {dest_type} ({dest_masked})\n"
            f"📊 <b>الحالة / Status:</b> مرفوض / Rejected\n\n"
            f"ℹ️ تمت إعادة كامل الرصيد المحجوز إلى محفظتك في متجر سب زون."
        )
    elif event_type == NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED:
        return (
            f"🚫 <b>تم إلغاء طلب السحب</b>\n"
            f"<b>Withdrawal Cancelled</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"📊 <b>الحالة / Status:</b> ملغي / Cancelled\n\n"
            f"ℹ️ تم إلغاء الطلب بناءً على رغبتك وإعادة الرصيد إلى محفظتك."
        )
    elif event_type == NOTIFICATION_TYPE_WITHDRAWAL_FAILED:
        return (
            f"⚠️ <b>تعذر إتمام عملية السحب</b>\n"
            f"<b>Withdrawal Processing Failed</b>\n\n"
            f"🆔 <b>المعرف / ID:</b> <code>{internal_id}</code>\n"
            f"💰 <b>المبلغ / Amount:</b> {amount} {currency}\n"
            f"📊 <b>الحالة / Status:</b> غير مكتمل / Failed\n\n"
            f"ℹ️ تمت إعادة الرصيد إلى محفظتك. يرجى مراجعة الدعم الفني للمساعدة."
        )
    else:
        return (
            f"ℹ️ <b>تحديث بخصوص طلب السحب</b>\n"
            f"🆔 <code>{internal_id}</code> — {amount} {currency}"
        )


def _format_high_value_alert_message(payload: dict[str, Any]) -> str:
    """Format operations team high-value withdrawal alert."""
    e = html.escape
    amount = e(str(payload.get("amount", "0.00")))
    currency = e(str(payload.get("currency", "EGP")))
    dest_type = e(str(payload.get("destination_type", "Wallet")))
    dest_masked = e(str(payload.get("destination_account_masked", "—")))
    internal_id = e(str(payload.get("internal_id", "")))
    customer_id = e(str(payload.get("customer_id", "")))
    status_val = e(str(payload.get("status", "REQUESTED")))

    return (
        f"🚨 <b>تنبيه عمليات: طلب سحب بمبلغ كبير | High-Value Withdrawal</b>\n\n"
        f"🆔 <b>المعرف / Internal ID:</b> <code>{internal_id}</code>\n"
        f"👤 <b>العميل / Customer ID:</b> <code>{customer_id}</code>\n"
        f"💰 <b>المبلغ / Amount:</b> <b>{amount} {currency}</b>\n"
        f"🏦 <b>الوجهة / Destination:</b> <b>{dest_type}</b> (<code>{dest_masked}</code>)\n"
        f"📊 <b>الحالة / Status:</b> <code>{status_val}</code>\n\n"
        f"⚠️ <b>يتطلب مراجعة واعتماد المسؤول قبل التنفيذ.</b>\n"
        f"Requires admin verification prior to payout execution."
    )


async def deliver_pending_withdrawal_notifications(
    db: Session,
    sender: Any,
    settings: Any,
    support_client: Any = None,
) -> int:
    """Deliver pending and stale withdrawal lifecycle notifications via Telegram outbox worker.

    Enforces Guardrails:
      - Atomic conditional claim UPDATE establishing (delivery_id, sending_started_at) lease ownership
      - Conditional terminal updates requiring matching claim timestamp
      - At-least-once delivery semantics (survives worker crashes, stale lease recovery after 300s)
      - Error classification: permanent 403/400 (sets attempts=5), 429 bounded pause, 5xx retryable
      - Attempt ceiling at 5 attempts (terminal exhaustion without deletion)
      - High-value alerts (>= 3000.00 EGP) routed to support group / forum topic
      - Zero mutations to financial ledger (UserWallet, WalletTransaction, WithdrawalRequest)
    """
    if sender is None and support_client is None:
        return 0

    now = datetime.now(UTC)
    stale_seconds = getattr(
        settings,
        "withdrawal_notification_sending_stale_seconds",
        WITHDRAWAL_NOTIFICATION_STALE_SECONDS_DEFAULT,
    )
    stale_threshold = now - timedelta(seconds=stale_seconds)

    # 1. Fetch candidate IDs (read-only query)
    candidate_ids = list(
        db.scalars(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.notification_type.in_(NOTIFICATION_TYPES_WITHDRAWAL_ALL),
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
        claim_time = datetime.now(UTC)

        # 2. Atomic claim UPDATE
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
                sending_started_at=claim_time,
                attempts=NotificationDelivery.attempts + 1,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()

        if claim_result.rowcount == 0:
            # Another concurrent worker claimed the row
            continue

        delivery = db.get(NotificationDelivery, delivery_id)
        if delivery is None:
            continue

        logger.info(
            "notification_claimed",
            extra={"fields": {"delivery_id": delivery_id, "attempts": delivery.attempts}},
        )

        try:
            payload = delivery.payload or {}
            is_high_value_alert = (
                delivery.notification_type == NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT
            )

            if is_high_value_alert:
                message_text = _format_high_value_alert_message(payload)
                recipient_id = int(delivery.recipient)
                thread_id = delivery.message_thread_id

                target_client = support_client or sender
                if not target_client:
                    logger.warning(
                        "withdrawal_alert_skipped_no_client",
                        extra={"fields": {"delivery_id": delivery_id}},
                    )
                    continue

                if hasattr(target_client, "send_message"):
                    if thread_id is not None:
                        try:
                            msg_result = await asyncio.to_thread(
                                target_client.send_message,
                                recipient_id,
                                message_text,
                                message_thread_id=thread_id,
                            )
                        except TypeError:
                            msg_result = await asyncio.to_thread(
                                target_client.send_message,
                                recipient_id,
                                message_text,
                            )
                    else:
                        msg_result = await asyncio.to_thread(
                            target_client.send_message,
                            recipient_id,
                            message_text,
                        )
                else:
                    msg_result = None
            else:
                message_text = _format_customer_withdrawal_message(
                    delivery.notification_type, payload
                )
                recipient_id = int(delivery.recipient)
                target_client = sender or support_client
                if not target_client:
                    logger.warning(
                        "withdrawal_notification_skipped_no_sender",
                        extra={"fields": {"delivery_id": delivery_id}},
                    )
                    continue

                msg_result = await asyncio.to_thread(
                    target_client.send_message,
                    recipient_id,
                    message_text,
                )

            # Extract telegram_message_id if returned
            telegram_msg_id = None
            if isinstance(msg_result, dict):
                telegram_msg_id = msg_result.get("message_id")

            # 3. Conditional terminal update: SENT
            sent_result = db.execute(
                update(NotificationDelivery)
                .where(
                    NotificationDelivery.id == delivery_id,
                    NotificationDelivery.status == "SENDING",
                    NotificationDelivery.sending_started_at == claim_time,
                )
                .values(
                    status="SENT",
                    sent_at=datetime.now(UTC),
                    telegram_message_id=telegram_msg_id,
                    last_error=None,
                )
                .execution_options(synchronize_session=False)
            )
            db.commit()

            if sent_result.rowcount == 0:
                logger.warning(
                    "notification_stale_lease_lost",
                    extra={"fields": {"delivery_id": delivery_id, "action": "sent"}},
                )
            else:
                logger.info(
                    "notification_sent",
                    extra={"fields": {"delivery_id": delivery_id, "recipient": delivery.recipient}},
                )
                delivered_count += 1

        except Exception as exc:
            is_permanent, retry_after = _classify_telegram_error(exc)

            if retry_after > 0:
                logger.warning(
                    "notification_rate_limited",
                    extra={"fields": {"delivery_id": delivery_id, "retry_after": retry_after}},
                )
                pause_sec = min(retry_after, 30)
                await asyncio.sleep(pause_sec)

            # If permanent (e.g. 403 bot blocked), exhaust attempts immediately to prevent further loops
            # Otherwise leave current attempts as-is
            failed_values: dict[str, Any] = {
                "status": "FAILED",
                "last_error": str(exc)[:500],
            }
            if is_permanent:
                failed_values["attempts"] = MAX_DELIVERY_ATTEMPTS

            fail_result = db.execute(
                update(NotificationDelivery)
                .where(
                    NotificationDelivery.id == delivery_id,
                    NotificationDelivery.status == "SENDING",
                    NotificationDelivery.sending_started_at == claim_time,
                )
                .values(**failed_values)
                .execution_options(synchronize_session=False)
            )
            db.commit()

            if fail_result.rowcount == 0:
                logger.warning(
                    "notification_stale_lease_lost",
                    extra={"fields": {"delivery_id": delivery_id, "action": "failed"}},
                )
            elif is_permanent:
                logger.warning(
                    "notification_terminal_failure",
                    extra={"fields": {"delivery_id": delivery_id, "error": str(exc)[:200]}},
                )
            else:
                logger.info(
                    "notification_retry",
                    extra={"fields": {"delivery_id": delivery_id, "error": str(exc)[:200]}},
                )

            # Check if now exhausted
            db.expire_all()
            reloaded = db.get(NotificationDelivery, delivery_id)
            if reloaded and reloaded.attempts >= MAX_DELIVERY_ATTEMPTS:
                logger.warning(
                    "notification_exhausted",
                    extra={"fields": {"delivery_id": delivery_id, "attempts": reloaded.attempts}},
                )

    return delivered_count
