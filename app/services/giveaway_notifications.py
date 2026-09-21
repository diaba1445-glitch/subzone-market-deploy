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

import asyncio
import html
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..logging_config import log_event
from ..models import (
    Giveaway,
    GiveawayAttempt,
    GiveawayAttemptNotificationSettings,
    GiveawayNotificationSettings,
    GiveawayParticipant,
    GiveawayWinner,
    NotificationDelivery,
    Product,
    User,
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
GIVEAWAY_TICKET_ATTEMPT = "GIVEAWAY_TICKET_ATTEMPT"
GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL = "telegram_giveaway_attempt"

DEFAULT_ATTEMPT_TOPIC_NAME_GIVEAWAY = "🎟 Giveaway Attempts"


# ---------------------------------------------------------------------------
# Settings Service
# ---------------------------------------------------------------------------

class GiveawayNotificationSettingsService:
    """Manages the GiveawayNotificationSettings singleton record."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_settings(self) -> GiveawayNotificationSettings:
        """Fetch or initialize the singleton settings row."""
        from sqlalchemy.exc import IntegrityError as _IntegrityError
        row = self.db.get(
            GiveawayNotificationSettings, GiveawayNotificationSettings.SINGLETON_ID
        )
        if row is None:
            from datetime import UTC, datetime as _dt
            row = GiveawayNotificationSettings(
                id=GiveawayNotificationSettings.SINGLETON_ID,
                enabled=True,
                updated_at=_dt.now(UTC),
                updated_by="system",
            )
            self.db.add(row)
            try:
                self.db.commit()
            except _IntegrityError:
                self.db.rollback()
                row = self.db.get(
                    GiveawayNotificationSettings, GiveawayNotificationSettings.SINGLETON_ID
                )
        return row

    def update_settings(
        self,
        enabled: bool | None = None,
        updated_by: str = "system",
    ) -> GiveawayNotificationSettings:
        """Update the singleton settings row."""
        row = self.get_settings()
        if enabled is not None:
            row.enabled = enabled
        row.updated_by = updated_by
        self.db.commit()
        self.db.refresh(row)
        return row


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

    # Respect the admin on/off toggle stored in giveaway_notification_settings.
    notif_settings = GiveawayNotificationSettingsService(db).get_settings()
    if not notif_settings.enabled:
        log_event(
            logger,
            "GIVEAWAY_NOTIFICATION_SKIPPED_DISABLED",
            giveaway_id=giveaway_id,
            notification_type=notification_type,
        )
        return

    thread_id = (
        getattr(settings, "giveaway_notifications_thread_id", None)
        or settings.support_general_thread_id
        or None
    )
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
    """Format a concise Giveaway admin notification as an HTML Telegram message.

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
    event_time = e(event_data.get("event_time") or "")

    # -----------------------------------------------------------------------
    # Event 1: GIVEAWAY_CREATED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_CREATED:
        prize_name = e(gw_info.get("prize_name") or "Prize")
        starts_str = e(gw_info.get("starts_at") or "N/A")
        ends_str = e(gw_info.get("ends_at") or "Until claimed")
        return (
            f"🎁 <b>Giveaway Created</b> — {gw_name} (<code>#{gw_id}</code>)\n"
            f"🎁 Prize: <b>{prize_name}</b> × {total_prizes}\n"
            f"📅 Starts: {starts_str}\n"
            f"⏳ Ends: {ends_str}\n"
            f"Status: {status_badge}"
        )

    # -----------------------------------------------------------------------
    # Event 2: GIVEAWAY_WINNER_SELECTED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_WINNER_SELECTED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f" (@{e(raw_username)})" if raw_username else ""
        tg_id = event_data.get("telegram_id")
        tg_id_str = str(tg_id) if tg_id is not None else "N/A"
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        winner_index = event_data.get("winner_index") or winners_selected
        ticket_num = event_data.get("ticket_number")
        ticket_str = f"#{ticket_num:02d}" if ticket_num is not None else "N/A"
        return (
            f"🏆 <b>Winner #{winner_index}/{total_prizes}</b> — {gw_name}\n"
            f"👤 {winner_name}{winner_username} | TG: <code>{tg_id_str}</code>\n"
            f"🎟 Ticket: <b>{ticket_str}</b>\n"
            f"🎁 Prize: {prize_name}\n"
            f"📦 Delivered: {prizes_delivered}/{total_prizes} | Remaining: {prizes_remaining} | Failed: {failed_deliveries}"
            + (f"\n⏰ {event_time}" if event_time else "")
        )

    # -----------------------------------------------------------------------
    # Event 3: GIVEAWAY_PRIZE_DELIVERED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_PRIZE_DELIVERED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f" (@{e(raw_username)})" if raw_username else ""
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        return (
            f"✅ <b>Prize Delivered</b> — {gw_name}\n"
            f"👤 {winner_name}{winner_username}\n"
            f"🎁 Prize: {prize_name}\n"
            f"📦 Progress: {prizes_delivered}/{total_prizes} delivered"
            + (f"\n⏰ {event_time}" if event_time else "")
        )

    # -----------------------------------------------------------------------
    # Event 4: GIVEAWAY_PRIZE_DELIVERY_FAILED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED:
        winner_name = e(event_data.get("winner_name") or "N/A")
        raw_username = event_data.get("winner_username")
        winner_username = f" (@{e(raw_username)})" if raw_username else ""
        prize_name = e(event_data.get("prize_name") or gw_info.get("prize_name") or "Prize")
        raw_error = str(event_data.get("error") or "Fulfillment error")
        safe_error = e(raw_error[:200])
        attempt_str = str(event_data.get("attempt") or 1)
        max_attempts_str = str(event_data.get("max_attempts") or 5)
        return (
            f"🚨 <b>Delivery Failed</b> — {gw_name}\n"
            f"👤 {winner_name}{winner_username} | 🎁 {prize_name}\n"
            f"⚠️ Attempt {attempt_str}/{max_attempts_str}\n"
            f"❌ Error: <code>{safe_error}</code>\n"
            "⚠️ <b>ACTION REQUIRED</b>"
        )

    # -----------------------------------------------------------------------
    # Event 5: GIVEAWAY_COMPLETED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_COMPLETED:
        ended_str = e(gw_info.get("ended_at") or event_time or "N/A")
        return (
            f"🏁 <b>Giveaway Completed</b> — {gw_name}\n"
            f"📦 {prizes_delivered}/{total_prizes} prizes delivered"
            + (f" | {failed_deliveries} failed" if failed_deliveries else "")
            + f"\n👥 {participants} participants | {entries} entries"
            + (f"\n⏰ {ended_str}" if ended_str else "")
        )

    # -----------------------------------------------------------------------
    # Event 6: GIVEAWAY_CANCELLED
    # -----------------------------------------------------------------------
    if notif_type == GIVEAWAY_EVENT_CANCELLED:
        ended_str = e(gw_info.get("ended_at") or event_time or "N/A")
        raw_reason = str(event_data.get("reason") or "Manual admin cancellation")
        safe_reason = e(raw_reason[:200])
        return (
            f"❌ <b>Giveaway Cancelled</b> — {gw_name}\n"
            f"📊 {prizes_delivered}/{total_prizes} prizes claimed | {participants} participants\n"
            f"📝 Reason: {safe_reason}"
            + (f"\n⏰ {ended_str}" if ended_str else "")
        )

    # Fallback generic format
    return (
        f"🎁 <b>Giveaway Event: {e(notif_type)}</b>\n"
        f"Giveaway: <b>{gw_name}</b> (<code>#{gw_id}</code>)"
    )


# ---------------------------------------------------------------------------
# Giveaway Attempt Notification Settings Service
# ---------------------------------------------------------------------------

class GiveawayAttemptNotificationSettingsService:
    """Manages the GiveawayAttemptNotificationSettings singleton record.

    Follows the same lazy-initialize pattern as GiveawayNotificationSettingsService
    and CustomerNotificationSettingsService.
    """

    DEFAULT_TOPIC_NAME = "🎟 Giveaway Attempts"
    DEFAULT_TOPIC_COLOR = 0x6FB9F0  # Blue

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_settings(self) -> GiveawayAttemptNotificationSettings:
        """Fetch or initialize the singleton settings row."""
        from sqlalchemy.exc import IntegrityError as _IntegrityError
        from datetime import UTC, datetime as _dt

        row = self.db.get(
            GiveawayAttemptNotificationSettings,
            GiveawayAttemptNotificationSettings.SINGLETON_ID,
        )
        if row is None:
            row = GiveawayAttemptNotificationSettings(
                id=GiveawayAttemptNotificationSettings.SINGLETON_ID,
                enabled=True,
                topic_thread_id=None,
                topic_name=self.DEFAULT_TOPIC_NAME,
                updated_at=_dt.now(UTC),
                updated_by="system",
            )
            self.db.add(row)
            try:
                self.db.commit()
            except _IntegrityError:
                self.db.rollback()
                row = self.db.get(
                    GiveawayAttemptNotificationSettings,
                    GiveawayAttemptNotificationSettings.SINGLETON_ID,
                )
        elif row.topic_name == "Giveaway Attempts":
            # Auto-upgrade legacy default without emoji
            row.topic_name = self.DEFAULT_TOPIC_NAME
            self.db.commit()
        return row

    def update_settings(
        self,
        enabled: bool | None = None,
        topic_thread_id: int | None = None,
        topic_name: str | None = None,
        updated_by: str = "system",
    ) -> GiveawayAttemptNotificationSettings:
        """Update toggle or topic configuration."""
        from datetime import UTC, datetime as _dt

        row = self.get_settings()
        if enabled is not None:
            row.enabled = enabled
        if topic_thread_id is not None:
            row.topic_thread_id = topic_thread_id if topic_thread_id > 0 else None
        if topic_name is not None and topic_name.strip():
            row.topic_name = topic_name.strip()[:128]
        row.updated_at = _dt.now(UTC)
        row.updated_by = updated_by
        self.db.commit()
        self.db.refresh(row)
        return row

    def sync_or_create_topic(
        self,
        support_client: "Any",
        chat_id: int,
        updated_by: str = "system",
    ) -> int | None:
        """Ensure the Forum Topic exists in the Telegram supergroup.

        If topic_thread_id is already stored, returns it immediately (idempotent).
        Otherwise creates a new Forum Topic via the Telegram API, persists the
        resulting message_thread_id, and returns it.
        """
        from datetime import UTC, datetime as _dt
        from sqlalchemy import select as _select

        # Row lock on non-sqlite to serialize concurrent topic creation across workers
        try:
            bind = self.db.get_bind()
            if bind and getattr(bind.dialect, "name", "") != "sqlite":
                stmt = (
                    _select(GiveawayAttemptNotificationSettings)
                    .where(GiveawayAttemptNotificationSettings.id == GiveawayAttemptNotificationSettings.SINGLETON_ID)
                    .with_for_update()
                )
            else:
                stmt = (
                    _select(GiveawayAttemptNotificationSettings)
                    .where(GiveawayAttemptNotificationSettings.id == GiveawayAttemptNotificationSettings.SINGLETON_ID)
                )
            settings = self.db.scalar(stmt)
        except Exception:
            settings = self.get_settings()

        if settings is None:
            settings = self.get_settings()

        if settings.topic_thread_id:
            return settings.topic_thread_id

        topic_name = settings.topic_name or self.DEFAULT_TOPIC_NAME
        try:
            res = support_client.create_forum_topic(
                chat_id=chat_id,
                name=topic_name,
                icon_color=self.DEFAULT_TOPIC_COLOR,
            )
            thread_id = res.get("message_thread_id") if isinstance(res, dict) else None
            if thread_id:
                settings.topic_thread_id = int(thread_id)
                settings.updated_at = _dt.now(UTC)
                settings.updated_by = updated_by
                self.db.commit()
                log_event(
                    logger,
                    "GIVEAWAY_ATTEMPT_NOTIFICATION_TOPIC_CREATED",
                    chat_id=chat_id,
                    thread_id=thread_id,
                    name=topic_name,
                )
                return int(thread_id)
        except Exception as exc:
            logger.warning(
                "giveaway_attempt_notification_topic_create_failed: chat_id=%s exc=%s",
                chat_id,
                exc,
            )
        return None


# ---------------------------------------------------------------------------
# Giveaway Attempt Notification — Enqueue (SAVEPOINT-isolated)
# ---------------------------------------------------------------------------

def enqueue_giveaway_attempt_notification(
    db: Session,
    attempt: Any,
    user: "User",
    giveaway: Any,
    result: str,
    settings: "Settings | None" = None,
) -> None:
    """Insert a PENDING NotificationDelivery row for a per-ticket-pick attempt event.

    Idempotency key: giveaway_attempt:{attempt_id}
    GiveawayAttempt.id is the auto-incremented PK — globally unique per real attempt.
    This prevents duplicate notifications without incorrectly collapsing any two
    distinct attempts.

    MUST be called inside the active DB transaction. Does NOT commit. Does NOT call Telegram.
    Uses db.begin_nested() (SAVEPOINT) to isolate IntegrityError from the giveaway transaction.

    Arguments:
        attempt: GiveawayAttempt ORM object (must have .id, .giveaway_id attributes).
        user: User ORM object (must have .telegram_user_id, .username).
        giveaway: Giveaway ORM object (must have .name attribute).
        result: "WIN" or "LOSS".
        settings: app Settings (needed for support group chat ID).
    """
    if settings is None:
        return

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        return

    # Respect the attempt on/off toggle
    notif_settings = GiveawayAttemptNotificationSettingsService(db).get_settings()
    if not notif_settings.enabled:
        log_event(
            logger,
            "GIVEAWAY_ATTEMPT_NOTIFICATION_SKIPPED_DISABLED",
            giveaway_id=attempt.giveaway_id,
            attempt_id=attempt.id,
        )
        return

    thread_id = notif_settings.topic_thread_id or None
    if chat_id > 0:
        thread_id = None  # Private chat — no threads

    # Build player identity string
    tg_id = getattr(user, "telegram_user_id", None)
    username = getattr(user, "username", None)
    player_str = f"@{username} (ID: {tg_id})" if username else f"No username (ID: {tg_id})"

    # Build idempotency key — attempt.id is unique per real attempt
    idem_key = f"giveaway_attempt:{attempt.id}"

    # Build compact payload for the delivery worker to render
    from datetime import UTC, datetime as _dt
    giveaway_name = getattr(giveaway, "name", None) or "N/A"
    ticket_number = getattr(attempt, "ticket_number", None)
    ticket_str = f"#{ticket_number:02d}" if ticket_number is not None else "N/A"
    now_str = _dt.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    payload = {
        "giveaway_id": attempt.giveaway_id,
        "giveaway_name": giveaway_name,
        "attempt_id": attempt.id,
        "ticket_number": ticket_number,
        "ticket_str": ticket_str,
        "result": result,
        "player_str": player_str,
        "event_time": now_str,
    }

    try:
        with db.begin_nested():  # SAVEPOINT
            delivery = NotificationDelivery(
                giveaway_id=attempt.giveaway_id,
                notification_type=GIVEAWAY_TICKET_ATTEMPT,
                channel=GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL,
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
            "GIVEAWAY_ATTEMPT_NOTIFICATION_SKIPPED_DUPLICATE",
            attempt_id=attempt.id,
            idempotency_key=idem_key,
        )
    else:
        log_event(
            logger,
            "GIVEAWAY_ATTEMPT_NOTIFICATION_ENQUEUED",
            attempt_id=attempt.id,
            result=result,
            giveaway_id=attempt.giveaway_id,
        )


# ---------------------------------------------------------------------------
# Formatter for GIVEAWAY_TICKET_ATTEMPT delivery worker
# ---------------------------------------------------------------------------

def format_giveaway_attempt_notification(delivery: "NotificationDelivery") -> str:
    """Format a concise giveaway ticket attempt admin notification."""
    e = html.escape
    payload = delivery.payload or {}

    giveaway_name = e(str(payload.get("giveaway_name") or "Giveaway"))
    ticket_str = e(str(payload.get("ticket_str") or "N/A"))
    result = str(payload.get("result") or "").upper()
    player_str = e(str(payload.get("player_str") or "Unknown"))
    event_time = e(str(payload.get("event_time") or ""))

    result_display = "WIN \U0001f3c6" if result == "WIN" else "LOSS \u274c"

    text = (
        f"\U0001f9f5 <b>Giveaway Ticket Attempt</b>\n\n"
        f"Campaign: <b>{giveaway_name}</b>\n"
        f"Player: {player_str}\n"
        f"Ticket {ticket_str} \u2192 {result_display}"
    )
    if event_time:
        text += f"\nTime: {event_time}"
    return text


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


# ---------------------------------------------------------------------------
# Giveaway Attempt Notification Delivery Worker (called from jobs.py)
# ---------------------------------------------------------------------------

async def deliver_pending_giveaway_attempt_notifications(
    db: Session,
    support_client: Any,
    settings: Any,
) -> int:
    """Deliver all eligible PENDING/FAILED/stale-SENDING giveaway attempt notifications.

    Ensures the dedicated Forum Topic (default: '🎟 Giveaway Attempts') exists in the
    Telegram supergroup before delivering. If topic_thread_id is missing, it is automatically
    created via support_client.create_forum_topic().
    """
    if support_client is None or settings is None:
        return 0

    settings_svc = GiveawayAttemptNotificationSettingsService(db)
    cfg = settings_svc.get_settings()
    if not cfg.enabled:
        stale_pending_cutoff = datetime.now(UTC) - timedelta(hours=24)
        db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.notification_type == GIVEAWAY_TICKET_ATTEMPT,
                NotificationDelivery.status == "PENDING",
                NotificationDelivery.created_at < stale_pending_cutoff,
            )
            .values(
                status="SKIPPED",
                last_error="Skipped: giveaway attempt notifications disabled for >24h",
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
        thread_id = await asyncio.to_thread(settings_svc.sync_or_create_topic, support_client, chat_id)

    stale_threshold = datetime.now(UTC) - timedelta(seconds=120)

    # Candidate deliveries: supports both new GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL and legacy telegram_group rows
    candidate_ids = list(
        db.scalars(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.notification_type == GIVEAWAY_TICKET_ATTEMPT,
                NotificationDelivery.channel.in_([GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL, GIVEAWAY_NOTIFICATION_CHANNEL]),
                NotificationDelivery.idempotency_key.isnot(None),
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < 5,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < 5,
                    ),
                ),
            )
            .limit(50)
        )
    )

    if not candidate_ids:
        return 0

    now = datetime.now(UTC)
    delivered_count = 0

    for delivery_id in candidate_ids:
        claim_result = db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.id == delivery_id,
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < 5,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < 5,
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

        text = format_giveaway_attempt_notification(delivery)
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
                        "GIVEAWAY_ATTEMPT_NOTIFICATION_THREAD_FALLBACK",
                        delivery_id=delivery_id,
                        chat_id=chat_id,
                        original_thread_id=target_thread,
                        error=str(send_exc)[:200],
                    )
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
            delivery.message_thread_id = target_thread
            delivery.telegram_message_id = msg_id
            db.commit()
            delivered_count += 1
            log_event(
                logger,
                "GIVEAWAY_ATTEMPT_NOTIFICATION_SENT",
                delivery_id=delivery_id,
                giveaway_id=delivery.giveaway_id,
                telegram_message_id=msg_id,
            )
        except Exception as exc:
            delivery.status = "FAILED"
            delivery.last_error = str(exc)[:500]
            db.commit()
            log_event(
                logger,
                "GIVEAWAY_ATTEMPT_NOTIFICATION_FAILED",
                delivery_id=delivery_id,
                giveaway_id=delivery.giveaway_id,
                error=str(exc)[:200],
            )

    return delivered_count
