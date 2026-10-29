"""app/services/purchase_notifications.py

Purchase notification delivery service for SubZone.

Architecture:
- enqueue_purchase_notification() runs INSIDE the financial transaction of
  PaymentService.process_webhook().  It only inserts a NotificationDelivery row
  with status=PENDING.  It never calls the Telegram API.  It uses a SAVEPOINT
  (db.begin_nested()) so that a duplicate-insert IntegrityError cannot poison the
  outer financial transaction.

- deliver_pending_purchase_notifications() is called from the run_periodic_jobs()
  async loop in jobs.py in its own separate SessionLocal session.  It claims
  deliveries with a single atomic conditional UPDATE (rowcount check) and then
  calls the Telegram API via asyncio.to_thread() so the blocking httpx call does
  not stall the async event loop.

Idempotency:
- The idempotency_key column "{order_id}:PURCHASE_PAID" in NotificationDelivery
  guarantees one purchase notification per order regardless of configuration
  changes to the destination chat after enqueue.
- The uq_notification_delivery 4-column constraint is preserved and continues to
  guard customer notifications.

Delivery state machine:
  PENDING → SENDING → SENT
  SENDING → FAILED (on Telegram error)
  FAILED  → PENDING (retry, subject to MAX_DELIVERY_ATTEMPTS)
  SENDING (stale, attempts < MAX) → re-claimed

Known limitation — at-least-once Telegram delivery:
  If the worker process crashes after sendMessage() returns but before
  telegram_message_id is committed to the DB, the delivery will be retried on the
  next job tick and Telegram may receive a second message.  This is an inherent
  two-phase limitation.  The system minimises the window but does not eliminate it.
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..logging_config import log_event
from ..models import NotificationDelivery, Order

if TYPE_CHECKING:
    from ..config import Settings
    from ..support_bot import SupportTelegramClient


logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PURCHASE_NOTIFICATION_TYPE = "PURCHASE_PAID"
PURCHASE_NOTIFICATION_CHANNEL = "telegram_group"
MAX_DELIVERY_ATTEMPTS = 5

# One group message per order, edited in place as the order moves through these stages.
# Every stage renders the order's *current* state, so out-of-order delivery is harmless.
PURCHASE_STAGES = ("PENDING", "PAID", "DELIVERED", "FAILED", "CANCELLED")
# Only PENDING/PAID open a message; later stages just update it (a late PAID send already shows the current state).
# This also keeps free giveaway/referral orders, which never get a PAID stage, out of the group.
_EDIT_ONLY_STAGES = {"PURCHASE_DELIVERED", "PURCHASE_FAILED", "PURCHASE_CANCELLED"}
_TRANSITION_STAGES = {
    "PAYMENT_PENDING": "PENDING",
    "FULFILLED": "DELIVERED",
    "FAILED": "FAILED",
    "CANCELLED": "CANCELLED",
}


# ---------------------------------------------------------------------------
# Enqueue (runs inside the financial DB transaction)
# ---------------------------------------------------------------------------

def enqueue_purchase_status_update(db: Session, order_id: int, new_status: str, settings: "Settings | None") -> None:
    """Queue a group-message update when an order enters a notified status (see _TRANSITION_STAGES)."""
    stage = _TRANSITION_STAGES.get(new_status)
    if stage is None or settings is None:
        return
    try:
        enqueue_purchase_notification(db, order_id, settings, stage=stage)
    except Exception:
        # A notification must never break an order transition.
        logger.warning("purchase_status_update_enqueue_failed: order_id=%s status=%s", order_id, new_status, exc_info=True)


def enqueue_purchase_notification(db: Session, order_id: int, settings: "Settings", stage: str = "PAID") -> None:
    """Insert a PENDING NotificationDelivery row for one purchase stage.

    MUST be called inside the same SQLAlchemy Session/transaction as
    PaymentService.process_webhook().  Does NOT commit.  Does NOT call Telegram.

    Uses a SAVEPOINT (db.begin_nested()) so that an IntegrityError on the
    idempotency_key unique constraint does not invalidate the outer financial
    transaction.

    If no effective support group chat is configured the row is NOT created and
    the financial transaction continues unaffected.
    """
    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        log_event(
            logger,
            "PURCHASE_NOTIFICATION_SKIPPED_NO_DESTINATION",
            order_id=order_id,
        )
        return

    thread_id: int | None = settings.support_general_thread_id or None
    if chat_id > 0:
        thread_id = None
    notification_type = f"PURCHASE_{stage}"
    idem_key = f"{order_id}:{notification_type}"

    try:
        with db.begin_nested():  # SAVEPOINT — IntegrityError stays contained here
            delivery = NotificationDelivery(
                order_id=order_id,
                notification_type=notification_type,
                channel=PURCHASE_NOTIFICATION_CHANNEL,
                recipient=str(chat_id),       # snapshotted destination
                message_thread_id=thread_id,  # snapshotted thread
                idempotency_key=idem_key,
                status="PENDING",
            )
            db.add(delivery)
    except IntegrityError:
        # idempotency_key UNIQUE violated — already enqueued for this order.
        # The SAVEPOINT was rolled back; the outer transaction is fully intact.
        log_event(
            logger,
            "PURCHASE_NOTIFICATION_SKIPPED_DUPLICATE",
            order_id=order_id,
            stage=stage,
        )
    else:
        log_event(logger, "PURCHASE_NOTIFICATION_ENQUEUED", order_id=order_id, stage=stage)


# ---------------------------------------------------------------------------
# Delivery worker (runs in its own session from run_periodic_jobs)
# ---------------------------------------------------------------------------

async def deliver_pending_purchase_notifications(
    db: Session,
    support_client: "SupportTelegramClient",
    settings: "Settings",
) -> None:
    """Deliver all eligible PENDING/FAILED/stale-SENDING purchase notifications.

    Called from the async run_periodic_jobs() loop.  Each delivery attempt is
    isolated: an exception in one delivery does not prevent others.

    The Telegram API call is wrapped in asyncio.to_thread() because
    SupportTelegramClient is a synchronous httpx client.
    """
    stale_threshold = datetime.now(UTC) - timedelta(
        seconds=settings.purchase_notification_sending_stale_seconds
    )

    # Fetch candidate delivery IDs (read-only; claim happens per-item via UPDATE).
    candidate_ids: list[int] = list(db.scalars(
        select(NotificationDelivery.id).where(
            NotificationDelivery.channel == PURCHASE_NOTIFICATION_CHANNEL,
            NotificationDelivery.notification_type.notin_(["GIVEAWAY_TICKET_ATTEMPT", "LUCK_EVENT_ATTEMPT", "NEW_CUSTOMER"]),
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
        # Oldest first, so an order's first stage is sent before later stages try to edit it.
        .order_by(NotificationDelivery.id)
    ))

    for delivery_id in candidate_ids:
        try:
            await _attempt_delivery(db, delivery_id, support_client, stale_threshold)
        except Exception:
            # Safety net — individual delivery errors must not kill the worker loop.
            logger.exception(
                "purchase_notification_attempt_unexpected_error",
                extra={"fields": {"delivery_id": delivery_id}},
            )


def _is_thread_error(exc: Exception) -> bool:
    """Return True if exc indicates Telegram rejected sendMessage due to message_thread_id/topic."""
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


async def _attempt_delivery(
    db: Session,
    delivery_id: int,
    support_client: "SupportTelegramClient",
    stale_threshold: datetime,
) -> None:
    """Attempt to claim and deliver one NotificationDelivery.

    Claim uses an atomic conditional UPDATE.  If rowcount == 0 another worker
    already owns this delivery or it has been exhausted — silently skip.
    """
    now = datetime.now(UTC)

    # -----------------------------------------------------------------------
    # Step 1: Atomic conditional claim UPDATE
    # -----------------------------------------------------------------------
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
        # Another worker claimed it, or it is exhausted / already SENT.
        return

    # -----------------------------------------------------------------------
    # Step 2: Re-fetch delivery and determine notification type
    # -----------------------------------------------------------------------
    delivery = db.get(NotificationDelivery, delivery_id)
    if delivery is None:
        return

    is_purchase = delivery.notification_type.startswith("PURCHASE_")
    edit_message_id: int | None = None
    is_giveaway_lifecycle = (
        delivery.notification_type.startswith("GIVEAWAY_")
        and delivery.notification_type != "GIVEAWAY_TICKET_ATTEMPT"
    )

    if is_purchase:
        order = db.scalar(
            select(Order)
            .where(Order.id == delivery.order_id)
            .options(
                selectinload(Order.user),
                selectinload(Order.product),
                selectinload(Order.payment),
            )
        )

        # Step 3: Payment canonical invariant check (only the "paid" stage claims a payment)
        if delivery.notification_type == PURCHASE_NOTIFICATION_TYPE and not _is_payment_confirmed(order):
            delivery.status = "FAILED"
            delivery.last_error = "Order not in confirmed payment state at delivery time"
            db.commit()
            log_event(
                logger,
                "PURCHASE_NOTIFICATION_SKIPPED_INVALID_PAYMENT_STATE",
                order_id=delivery.order_id,
                delivery_id=delivery_id,
            )
            return

        if order is None:
            delivery.status = "FAILED"
            delivery.last_error = "Order not found"
            db.commit()
            return

        edit_message_id = _existing_purchase_message_id(db, delivery)
        if edit_message_id is None and delivery.notification_type in _EDIT_ONLY_STAGES:
            delivery.status = "SKIPPED"
            delivery.last_error = "No earlier purchase message to update"
            db.commit()
            return

        text = _format_purchase_notification(order)
        log_event(
            logger,
            "PURCHASE_NOTIFICATION_SENDING",
            order_id=delivery.order_id,
            delivery_id=delivery_id,
            attempt=delivery.attempts,
        )
    elif is_giveaway_lifecycle:
        from .giveaway_notifications import format_giveaway_admin_notification

        text = format_giveaway_admin_notification(delivery, db=db)
        log_event(
            logger,
            "GIVEAWAY_NOTIFICATION_SENDING",
            giveaway_id=delivery.giveaway_id,
            notification_type=delivery.notification_type,
            delivery_id=delivery_id,
            attempt=delivery.attempts,
        )
    else:
        # Unknown notification type — mark failed and skip
        delivery.status = "FAILED"
        delivery.last_error = f"Unsupported notification type: {delivery.notification_type}"
        db.commit()
        return

    # -----------------------------------------------------------------------
    # Step 4: Read destination FROM the delivery row (never re-resolve settings)
    # -----------------------------------------------------------------------
    chat_id = int(delivery.recipient)
    thread_id: int | None = delivery.message_thread_id

    # -----------------------------------------------------------------------
    # Step 6: Deliver — synchronous client offloaded to thread pool
    # -----------------------------------------------------------------------
    try:
        result_msg = None
        if edit_message_id is not None:
            result_msg = await _edit_purchase_message(support_client, chat_id, edit_message_id, text)
        try:
            if result_msg is None:
                result_msg = await asyncio.to_thread(
                    support_client.send_message,
                    chat_id,
                    text,
                    parse_mode="HTML",
                    message_thread_id=thread_id,
                )
        except Exception as send_exc:
            if thread_id is not None and _is_thread_error(send_exc):
                log_event(
                    logger,
                    "PURCHASE_NOTIFICATION_THREAD_FALLBACK",
                    delivery_id=delivery_id,
                    order_id=delivery.order_id,
                    giveaway_id=delivery.giveaway_id,
                    chat_id=chat_id,
                    original_thread_id=thread_id,
                    error=str(send_exc)[:200],
                )
                result_msg = await asyncio.to_thread(
                    support_client.send_message,
                    chat_id,
                    text,
                    parse_mode="HTML",
                    message_thread_id=None,
                )
            else:
                raise send_exc

        delivery.status = "SENT"
        delivery.sent_at = datetime.now(UTC)
        delivery.telegram_message_id = (result_msg or {}).get("message_id")
        log_event(
            logger,
            "PURCHASE_NOTIFICATION_SENT",
            order_id=delivery.order_id,
            delivery_id=delivery_id,
            telegram_message_id=delivery.telegram_message_id,
        )
    except Exception as exc:
        delivery.status = "FAILED"
        delivery.last_error = str(exc)[:1000]
        log_event(
            logger,
            "PURCHASE_NOTIFICATION_FAILED",
            order_id=delivery.order_id,
            delivery_id=delivery_id,
            error=str(exc)[:200],
        )
    finally:
        db.commit()


def _existing_purchase_message_id(db: Session, delivery: NotificationDelivery) -> int | None:
    """Telegram message id of the order's first sent purchase message in the same chat, if any."""
    return db.scalar(
        select(NotificationDelivery.telegram_message_id)
        .where(
            NotificationDelivery.order_id == delivery.order_id,
            NotificationDelivery.id != delivery.id,
            NotificationDelivery.notification_type.startswith("PURCHASE_"),
            NotificationDelivery.recipient == delivery.recipient,
            NotificationDelivery.status == "SENT",
            NotificationDelivery.telegram_message_id.isnot(None),
        )
        .order_by(NotificationDelivery.id)
        .limit(1)
    )


async def _edit_purchase_message(
    support_client: "SupportTelegramClient", chat_id: int, message_id: int, text: str
) -> dict | None:
    """Edit the order's message in place. Returns None when it is gone, so the caller sends a new one."""
    try:
        await asyncio.to_thread(support_client.edit_message_text, chat_id, message_id, text, parse_mode="HTML")
    except Exception as exc:
        err = str(exc).lower()
        if "message is not modified" in err:
            return {"message_id": message_id}
        if "message to edit not found" in err or "message can't be edited" in err:
            return None
        raise
    return {"message_id": message_id}


# ---------------------------------------------------------------------------
# Payment canonical invariant
# ---------------------------------------------------------------------------

def _is_payment_confirmed(order: Order | None) -> bool:
    """Return True only when the order has a durably confirmed payment.

    Canonical invariant:
        order.payment_confirmed_at IS NOT NULL
        AND order.payment.status == "COMPLETED"

    Downstream fulfillment statuses (FULFILLMENT_PENDING, FULFILLMENT_PROCESSING,
    FULFILLED) are NOT used as payment confirmation evidence.
    """
    if order is None:
        return False
    if order.payment_confirmed_at is None:
        return False
    if order.payment is None:
        return False
    return order.payment.status == "COMPLETED"


# ---------------------------------------------------------------------------
# Message formatter
# ---------------------------------------------------------------------------

_PURCHASE_STATUS_LABELS = {
    "PENDING_PAYMENT": "🕓 Pending payment",
    "PAYMENT_CREATED": "🕓 Pending payment",
    "PAYMENT_PENDING": "🕓 Pending payment",
    "PAYMENT_CONFIRMED": "💰 Paid — pending delivery",
    "FULFILLMENT_PENDING": "💰 Paid — pending delivery",
    "FULFILLMENT_PROCESSING": "💰 Paid — pending delivery",
    "FULFILLMENT_REVIEW": "💰 Paid — delivery under review",
    "FULFILLED": "✅ Delivered",
    "CANCELLED": "🚫 Cancelled",
    "REFUND_PENDING": "↩️ Refund pending",
    "REFUNDED": "↩️ Refunded",
}


def _purchase_status_label(order: Order) -> str:
    if order.status == "FAILED":
        return "❌ Delivery failed" if _is_payment_confirmed(order) else "❌ Payment failed"
    return _PURCHASE_STATUS_LABELS.get(order.status, html.escape(str(order.status)))


def _format_purchase_notification(order: Order) -> str:
    """Format a purchase notification as an HTML Telegram message.

    All dynamic / user-controlled values are passed through html.escape() to
    prevent tag injection in HTML parse mode.
    """
    e = html.escape

    user = order.user
    product = order.product
    payment = order.payment

    # Customer display
    first_name = e(user.first_name or "") if user else ""
    last_name = e(user.last_name or "") if user else ""
    full_name = f"{first_name} {last_name}".strip() or "N/A"
    username = f"@{e(user.username)}" if (user and user.username) else "—"
    tg_id = str(user.telegram_user_id) if user else "N/A"

    # Product display
    product_name = e(
        (product.custom_name or product.name) if product else "N/A"
    )
    delivery_type = e(str(product.delivery_type or "N/A")) if product else "N/A"

    # Order financials
    qty = str(order.quantity)
    unit_price = str(order.customer_price or "N/A")
    total = str(payment.amount if payment else (order.customer_amount or "N/A"))
    currency = e(order.currency or "EGP")

    # Payment details
    wallet = e(str(payment.wallet_method or "N/A")) if payment else "N/A"
    tx_id = payment.gateway_transaction_id if payment else None
    tx_suffix = f"…{e(str(tx_id)[-6:])}" if tx_id else "N/A"
    ref = payment.gateway_reference if payment else None
    ref_suffix = f"…{e(str(ref)[-6:])}" if ref else "N/A"

    # Timestamps
    confirmed_at = (
        order.payment_confirmed_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if order.payment_confirmed_at
        else "N/A"
    )

    return (
        "🛒 <b>New Purchase</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Status:</b>     {_purchase_status_label(order)}\n"
        f"<b>Order:</b>      <code>{e(order.internal_order_id or str(order.id))}</code>\n"
        f"<b>Confirmed:</b>  {confirmed_at}\n"
        "\n"
        "<b>Customer</b>\n"
        f"  Name:      {full_name}\n"
        f"  Username:  {username}\n"
        f"  Telegram:  <code>{tg_id}</code>\n"
        "\n"
        "<b>Product</b>\n"
        f"  {product_name}\n"
        f"  Type:      {delivery_type}\n"
        f"  Qty:       {qty}\n"
        f"  Unit:      {unit_price} {currency}\n"
        f"  Total:     <b>{total} {currency}</b>\n"
        "\n"
        "<b>Payment</b>\n"
        f"  Method:    {wallet}\n"
        f"  Tx:        <code>{tx_suffix}</code>\n"
        f"  Ref:       <code>{ref_suffix}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )
