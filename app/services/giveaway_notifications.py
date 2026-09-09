"""app/services/giveaway_notifications.py

Giveaway Admin Notification Service for SubZone.

Scope:
- Exclusively for Admin / Staff operational notifications.
- Sent to the configured SubZone Support Telegram group (General thread/topic).
- NEVER sent to giveaway participants or customers.
- NO participant or entry level notifications (zero GIVEAWAY_ENTRY notifications).

Architecture & Invariants:
- Reuses the existing NotificationDelivery model and periodic background worker.
- At enqueue time:
    - recipient is snapshotted from settings.effective_support_group_chat_id()
    - message_thread_id is snapshotted from settings.support_general_thread_id
    - An authoritative EVENT SNAPSHOT is persisted in NotificationDelivery.payload JSON
      to prevent delayed worker executions from displaying skewed bundle stats.
- SAVEPOINT isolation:
    - Uses db.begin_nested() to ensure an IntegrityError on duplicate enqueue
      never invalidates or rolls back the outer business transaction.
- Deterministic idempotency keys:
    - giveaway:<giveaway_id>:CREATED
    - giveaway:<giveaway_id>:WINNER_SELECTED:<winner_id>
    - giveaway:<giveaway_id>:PRIZE_DELIVERED:<winner_id>
    - giveaway:<giveaway_id>:PRIZE_DELIVERY_FAILED:<winner_id>
    - giveaway:<giveaway_id>:COMPLETED
    - giveaway:<giveaway_id>:CANCELLED
- Formatting:
    - 100% HTML-safe: all user and dynamic inputs pass through html.escape().
    - Safe error truncation, credentials/secrets never exposed.
"""
from __future__ import annotations

import html
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..logging_config import log_event
from ..models import (
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayWinner,
    NotificationDelivery,
    Product,
)

if TYPE_CHECKING:
    from ..config import Settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GIVEAWAY_NOTIFICATION_CHANNEL = "telegram_group"

GIVEAWAY_EVENT_CREATED = "GIVEAWAY_CREATED"
GIVEAWAY_EVENT_WINNER_SELECTED = "GIVEAWAY_WINNER_SELECTED"
GIVEAWAY_EVENT_PRIZE_DELIVERED = "GIVEAWAY_PRIZE_DELIVERED"
GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED = "GIVEAWAY_PRIZE_DELIVERY_FAILED"
GIVEAWAY_EVENT_COMPLETED = "GIVEAWAY_COMPLETED"
GIVEAWAY_EVENT_CANCELLED = "GIVEAWAY_CANCELLED"


# ---------------------------------------------------------------------------
# Status Mapping Display Helper
# ---------------------------------------------------------------------------

def get_giveaway_status_display(
    status: str,
    failed_count: int = 0,
    delivered_count: int = 0,
    total_prizes: int = 0,
) -> str:
    """Map canonical database Giveaway status to human-readable Telegram label.

    Display labels only — does not alter database state.
    """
    clean_status = (status or "").upper()

    if clean_status == "CANCELLED":
        return "❌ CANCELLED"
    if clean_status == "DRAFT":
        return "⚪ DRAFT"
    if clean_status == "SCHEDULED":
        return "🟡 SCHEDULED"
    if clean_status == "PAUSED":
        return "⏸️ PAUSED"
    if clean_status == "ACTIVE":
        if total_prizes > 0 and delivered_count > 0 and delivered_count < total_prizes:
            return "🟢 ACTIVE"
        return "🟢 ACTIVE"
    if clean_status == "ENDED":
        if failed_count > 0:
            return "🚨 ATTENTION REQUIRED"
        if total_prizes > 0 and delivered_count >= total_prizes:
            return "✅ COMPLETED"
        return "🏁 ENDED"

    return clean_status


# ---------------------------------------------------------------------------
# Authoritative Event-Time Snapshot Builder
# ---------------------------------------------------------------------------

def build_giveaway_bundle_snapshot(
    db: Session,
    giveaway_id: int,
    winner_id: int | None = None,
    extra_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute and return an authoritative snapshot of the Giveaway bundle at event time.

    This dictionary is persisted in NotificationDelivery.payload JSON so that
    subsequent workers render the exact state at the time of the event.
    """
    extra = extra_data or {}
    gw = db.scalar(
        select(Giveaway)
        .where(Giveaway.id == giveaway_id)
        .options(selectinload(Giveaway.product))
    )
    if gw is None:
        return {}

    total_prizes = gw.winner_count
    winners_selected = (
        db.scalar(
            select(func.count(GiveawayWinner.id)).where(
                GiveawayWinner.giveaway_id == giveaway_id
            )
        )
        or 0
    )
    prizes_delivered = (
        db.scalar(
            select(func.count(GiveawayWinner.id)).where(
                GiveawayWinner.giveaway_id == giveaway_id,
                GiveawayWinner.fulfillment_status == "FULFILLED",
            )
        )
        or 0
    )
    failed_deliveries = (
        db.scalar(
            select(func.count(GiveawayWinner.id)).where(
                GiveawayWinner.giveaway_id == giveaway_id,
                GiveawayWinner.fulfillment_status == "FAILED",
            )
        )
        or 0
    )
    prizes_remaining = max(0, total_prizes - prizes_delivered)

    participants = (
        db.scalar(
            select(func.count(GiveawayParticipant.id)).where(
                GiveawayParticipant.giveaway_id == giveaway_id
            )
        )
        or 0
    )
    entries = (
        db.scalar(
            select(func.count(GiveawayAttempt.id)).where(
                GiveawayAttempt.giveaway_id == giveaway_id
            )
        )
        or 0
    )

    prize_name = (
        (gw.product.custom_name or gw.product.name)
        if gw.product
        else ("Custom Winner Message" if getattr(gw, "winner_message", None) else "N/A")
    )

    starts_str = (
        gw.starts_at.strftime("%Y-%m-%d %H:%M:%S UTC") if gw.starts_at else "N/A"
    )
    ends_str = (
        gw.ends_at.strftime("%Y-%m-%d %H:%M:%S UTC") if gw.ends_at else "Until claimed"
    )
    ended_str = (
        gw.ended_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if gw.ended_at
        else datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    )

    # Winner details if this is a winner/prize event
    winner_dict: dict[str, Any] = {}
    if winner_id is not None:
        winner = db.scalar(
            select(GiveawayWinner)
            .where(GiveawayWinner.id == winner_id)
            .options(
                selectinload(GiveawayWinner.user),
                selectinload(GiveawayWinner.ticket),
                selectinload(GiveawayWinner.product),
            )
        )
        if winner is not None:
            user = winner.user
            first_name = (user.first_name or "") if user else ""
            last_name = (user.last_name or "") if user else ""
            full_name = f"{first_name} {last_name}".strip() or "N/A"
            username = user.username if (user and user.username) else None
            tg_id = user.telegram_user_id if user else None

            # Calculate 1-based winner index
            prior_winners = (
                db.scalar(
                    select(func.count(GiveawayWinner.id)).where(
                        GiveawayWinner.giveaway_id == giveaway_id,
                        GiveawayWinner.won_at <= winner.won_at,
                    )
                )
                or 1
            )

            winner_prize_name = (
                (winner.product.custom_name or winner.product.name)
                if winner.product
                else prize_name
            )

            winner_dict = {
                "winner_id": winner.id,
                "winner_name": full_name,
                "winner_username": username,
                "telegram_id": tg_id,
                "ticket_number": winner.ticket.number if winner.ticket else None,
                "winner_index": prior_winners,
                "prize_name": winner_prize_name,
                "won_at": (
                    winner.won_at.strftime("%Y-%m-%d %H:%M:%S UTC")
                    if winner.won_at
                    else "N/A"
                ),
                "fulfillment_status": winner.fulfillment_status,
            }

    bundle_data = {
        "total_prizes": total_prizes,
        "winners_selected": winners_selected,
        "prizes_delivered": prizes_delivered,
        "prizes_remaining": prizes_remaining,
        "failed_deliveries": failed_deliveries,
        "participants": participants,
        "entries": entries,
    }

    giveaway_info = {
        "id": gw.id,
        "name": gw.name,
        "status": gw.status,
        "starts_at": starts_str,
        "ends_at": ends_str,
        "ended_at": ended_str,
        "prize_name": prize_name,
    }

    event_data = {
        **winner_dict,
        **extra,
        "event_time": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    return {
        "bundle": bundle_data,
        "giveaway": giveaway_info,
        "event_data": event_data,
    }


# ---------------------------------------------------------------------------
# Enqueue Logic (SAVEPOINT-isolated inside the business transaction)
# ---------------------------------------------------------------------------

def enqueue_giveaway_notification(
    db: Session,
    giveaway_id: int,
    notification_type: str,
    winner_id: int | None = None,
    order_id: int | None = None,
    settings: "Settings | None" = None,
    extra_data: dict[str, Any] | None = None,
) -> None:
    """Insert a PENDING NotificationDelivery row for an admin Giveaway event.

    MUST be called inside the active DB transaction. Does NOT commit. Does NOT call Telegram.
    Uses db.begin_nested() (SAVEPOINT) to isolate IntegrityError.
    """
    if settings is None:
        return

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        log_event(
            logger,
            "GIVEAWAY_NOTIFICATION_SKIPPED_NO_DESTINATION",
            giveaway_id=giveaway_id,
            notification_type=notification_type,
        )
        return

    thread_id = settings.support_general_thread_id or None
    if chat_id > 0:
        thread_id = None

    # Deterministic idempotency key
    if notification_type == GIVEAWAY_EVENT_CREATED:
        idem_key = f"giveaway:{giveaway_id}:CREATED"
    elif notification_type == GIVEAWAY_EVENT_WINNER_SELECTED:
        idem_key = f"giveaway:{giveaway_id}:WINNER_SELECTED:{winner_id}"
    elif notification_type == GIVEAWAY_EVENT_PRIZE_DELIVERED:
        idem_key = f"giveaway:{giveaway_id}:PRIZE_DELIVERED:{winner_id}"
    elif notification_type == GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED:
        idem_key = f"giveaway:{giveaway_id}:PRIZE_DELIVERY_FAILED:{winner_id}"
    elif notification_type == GIVEAWAY_EVENT_COMPLETED:
        idem_key = f"giveaway:{giveaway_id}:COMPLETED"
    elif notification_type == GIVEAWAY_EVENT_CANCELLED:
        idem_key = f"giveaway:{giveaway_id}:CANCELLED"
    else:
        idem_key = f"giveaway:{giveaway_id}:{notification_type}"

    # Build the event-time snapshot
    payload = build_giveaway_bundle_snapshot(
        db, giveaway_id, winner_id=winner_id, extra_data=extra_data
    )

    try:
        with db.begin_nested():  # SAVEPOINT
            delivery = NotificationDelivery(
                order_id=order_id,
                giveaway_id=giveaway_id,
                giveaway_winner_id=winner_id,
                notification_type=notification_type,
                channel=GIVEAWAY_NOTIFICATION_CHANNEL,
                recipient=str(chat_id),
                message_thread_id=thread_id,
                idempotency_key=idem_key,
                payload=payload,
                status="PENDING",
            )
            db.add(delivery)
    except IntegrityError:
        log_event(
            logger,
            "GIVEAWAY_NOTIFICATION_SKIPPED_DUPLICATE",
            giveaway_id=giveaway_id,
            notification_type=notification_type,
            idempotency_key=idem_key,
        )
    else:
        log_event(
            logger,
            "GIVEAWAY_NOTIFICATION_ENQUEUED",
            giveaway_id=giveaway_id,
            notification_type=notification_type,
            idempotency_key=idem_key,
        )


# ---------------------------------------------------------------------------
# HTML Formatter for Giveaway Admin Notifications
# ---------------------------------------------------------------------------

def format_giveaway_admin_notification(
    delivery: NotificationDelivery,
    db: Session | None = None,
) -> str:
    """Format a Giveaway admin notification as an HTML Telegram message.

    Renders primarily from the persisted delivery.payload snapshot to ensure
    delayed worker runs do not produce skewed statistics.
    """
    e = html.escape
    payload = delivery.payload or {}
    bundle = payload.get("bundle", {})
    gw_info = payload.get("giveaway", {})
    event_data = payload.get("event_data", {})

    # Fallback to DB if payload was not recorded
    if not gw_info and db is not None and delivery.giveaway_id:
        fallback_snapshot = build_giveaway_bundle_snapshot(
            db, delivery.giveaway_id, winner_id=delivery.giveaway_winner_id
        )
        bundle = fallback_snapshot.get("bundle", {})
        gw_info = fallback_snapshot.get("giveaway", {})
        event_data = fallback_snapshot.get("event_data", {})

    gw_name = e(gw_info.get("name") or "Giveaway")
    gw_id = gw_info.get("id") or delivery.giveaway_id or "N/A"
    raw_status = gw_info.get("status") or "ACTIVE"

    total_prizes = bundle.get("total_prizes", 1)
    winners_selected = bundle.get("winners_selected", 0)
    prizes_delivered = bundle.get("prizes_delivered", 0)
    prizes_remaining = bundle.get("prizes_remaining", max(0, total_prizes - prizes_delivered))
    failed_deliveries = bundle.get("failed_deliveries", 0)
    participants = bundle.get("participants", 0)
    entries = bundle.get("entries", 0)

    status_badge = get_giveaway_status_display(
        raw_status,
        failed_count=failed_deliveries,
        delivered_count=prizes_delivered,
        total_prizes=total_prizes,
    )

    notif_type = delivery.notification_type

    # -----------------------------------------------------------------------
    # Common Bundle Progress Block
    # -----------------------------------------------------------------------
    def _bundle_progress_block(include_progress_line: bool = False) -> str:
        lines = [
            "━━━━━━━━━━━━━━━━━━━━",
            "📦 <b>BUNDLE PROGRESS</b>\n",
            f"Winners Selected: {winners_selected} / {total_prizes}",
            f"Prizes Delivered: {prizes_delivered} / {total_prizes}",
            f"Prizes Remaining: {prizes_remaining}",
            f"Failed Deliveries: {failed_deliveries}",
        ]
        if include_progress_line:
            lines.append(f"Delivery Progress: {prizes_delivered} / {total_prizes}")
        return "\n".join(lines)

    # -----------------------------------------------------------------------
    # Event 1: GIVEAWAY_CREATED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_CREATED:
        prize_name = e(gw_info.get("prize_name") or "Prize")
        starts_str = e(gw_info.get("starts_at") or "N/A")
        ends_str = e(gw_info.get("ends_at") or "Until claimed")
        return (
            "🎁 <b>GIVEAWAY CREATED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            f"Status: {status_badge}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📦 <b>BUNDLE</b>\n\n"
            f"Total Prizes: {total_prizes}\n"
            f"Winners: 0 / {total_prizes}\n"
            f"Delivered: 0 / {total_prizes}\n"
            f"Remaining: {total_prizes}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📋 <b>PRIZES</b>\n\n"
            f"{prize_name} × {total_prizes}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📅 <b>SCHEDULE</b>\n\n"
            f"Starts: {starts_str}\n"
            f"Ends: {ends_str}"
        )

    # -----------------------------------------------------------------------
    # Event 2: GIVEAWAY_WINNER_SELECTED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_WINNER_SELECTED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f"@{e(raw_username)}" if raw_username else "—"
        tg_id = event_data.get("telegram_id")
        tg_id_str = str(tg_id) if tg_id is not None else "N/A"
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        winner_index = event_data.get("winner_index") or winners_selected
        ticket_num = event_data.get("ticket_number")
        ticket_str = f"#{ticket_num:02d}" if ticket_num is not None else "N/A"
        starts_str = e(gw_info.get("starts_at") or "N/A")
        ends_str = e(gw_info.get("ends_at") or "Until claimed")
        won_at_str = e(event_data.get("won_at") or event_data.get("event_time") or "N/A")

        return (
            "🏆 <b>GIVEAWAY WINNER SELECTED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            f"Status: {status_badge}\n\n"
            f"{_bundle_progress_block(include_progress_line=False)}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👑 <b>NEW WINNER</b>\n\n"
            f"Name: {winner_name}\n"
            f"Username: {winner_username}\n"
            f"Telegram ID: <code>{tg_id_str}</code>\n"
            f"Ticket: <b>{ticket_str}</b>\n\n"
            "🎁 Prize:\n"
            f"<b>{prize_name}</b>\n\n"
            f"Winner: {winner_index} of {total_prizes}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📊 <b>GIVEAWAY STATS</b>\n\n"
            f"Participants: {participants}\n"
            f"Entries: {entries}\n\n"
            f"Start: {starts_str}\n"
            f"End: {ends_str}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "⏰ <b>EVENT</b>\n\n"
            f"Winner selected:\n{won_at_str}"
        )

    # -----------------------------------------------------------------------
    # Event 3: GIVEAWAY_PRIZE_DELIVERED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_PRIZE_DELIVERED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f"@{e(raw_username)}" if raw_username else "—"
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        completed_at = e(event_data.get("event_time") or "N/A")

        return (
            "✅ <b>GIVEAWAY PRIZE DELIVERED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            f"Status: {status_badge}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🏆 <b>WINNER</b>\n\n"
            f"Name: {winner_name}\n"
            f"Username: {winner_username}\n\n"
            "🎁 Prize:\n"
            f"<b>{prize_name}</b>\n\n"
            f"{_bundle_progress_block(include_progress_line=True)}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "⏰ <b>EVENT</b>\n\n"
            f"Completed:\n{completed_at}"
        )

    # -----------------------------------------------------------------------
    # Event 4: GIVEAWAY_PRIZE_DELIVERY_FAILED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f"@{e(raw_username)}" if raw_username else "—"
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        raw_error = str(event_data.get("error") or "Fulfillment error")
        safe_error = e(raw_error[:300])

        attempt_str = str(event_data.get("attempt") or 1)
        max_attempts_str = str(event_data.get("max_attempts") or 5)

        return (
            "🚨 <b>GIVEAWAY PRIZE DELIVERY FAILED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            f"Status: {status_badge}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🏆 <b>WINNER</b>\n\n"
            f"Name: {winner_name}\n"
            f"Username: {winner_username}\n\n"
            "🎁 Prize:\n"
            f"<b>{prize_name}</b>\n\n"
            f"{_bundle_progress_block(include_progress_line=False)}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "❌ <b>DELIVERY</b>\n\n"
            "Status: <b>FAILED</b>\n"
            f"Attempt: {attempt_str} / {max_attempts_str}\n\n"
            "Error:\n"
            f"<code>{safe_error}</code>\n\n"
            "⚠️ <b>ACTION REQUIRED</b>"
        )

    # -----------------------------------------------------------------------
    # Event 5: GIVEAWAY_COMPLETED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_COMPLETED:
        starts_str = e(gw_info.get("starts_at") or "N/A")
        ended_str = e(gw_info.get("ended_at") or "N/A")

        return (
            "🏁 <b>GIVEAWAY COMPLETED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            f"Status: {status_badge}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📦 <b>FINAL PROGRESS</b>\n\n"
            f"Winners Selected: {winners_selected} / {total_prizes}\n"
            f"Prizes Delivered: {prizes_delivered} / {total_prizes}\n"
            f"Prizes Remaining: {prizes_remaining}\n"
            f"Failed Deliveries: {failed_deliveries}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📊 <b>STATS</b>\n\n"
            f"Participants: {participants}\n"
            f"Entries: {entries}\n\n"
            f"Started: {starts_str}\n"
            f"Ended: {ended_str}"
        )

    # -----------------------------------------------------------------------
    # Event 6: GIVEAWAY_CANCELLED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_CANCELLED:
        ended_str = e(gw_info.get("ended_at") or "N/A")
        raw_reason = str(event_data.get("reason") or "Manual admin cancellation")
        safe_reason = e(raw_reason[:200])

        return (
            "❌ <b>GIVEAWAY CANCELLED</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <b>GIVEAWAY BUNDLE</b>\n\n"
            f"Name: <b>{gw_name}</b>\n"
            f"ID: <code>#{gw_id}</code>\n"
            "Status: ❌ CANCELLED\n\n"
            f"{_bundle_progress_block(include_progress_line=False)}\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📊 <b>STATS</b>\n\n"
            f"Participants: {participants}\n"
            f"Entries: {entries}\n\n"
            f"Cancelled: {ended_str}\n"
            f"Reason: {safe_reason}"
        )

    # Fallback generic format
    return (
        f"🎁 <b>Giveaway Notification ({e(notif_type)})</b>\n"
        f"Giveaway: <b>{gw_name}</b> (#{gw_id})"
    )
