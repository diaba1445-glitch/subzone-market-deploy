"""app/services/campaign_broadcast.py

Durable outbox-based Global Campaign Winner Broadcast service.
Provides:
1. Enqueueing of durable winner broadcast jobs in `notification_deliveries`.
2. Asynchronous background delivery worker with ~25 msgs/sec pacing,
   checkpoint resumption, and failure isolation.
3. Recovery helper for DRAWN campaigns with missing broadcast jobs.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..i18n import resolve_lang, t_campaign_winner_broadcast
from ..models import AuditLog, Campaign, CampaignDraw, CampaignPrize, CampaignWinner, NotificationDelivery, User, utc_now

if TYPE_CHECKING:
    from ..config import Settings

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST = "CAMPAIGN_WINNER_BROADCAST"
CAMPAIGN_BROADCAST_CHANNEL = "telegram_broadcast"
BROADCAST_PACING_SECONDS = 0.04  # ~25 messages/second (respects Telegram 30/s limit)
CHECKPOINT_INTERVAL = 50         # Commit checkpoint every 50 users to prevent replay on crash


def enqueue_campaign_winner_broadcast(
    db: Session,
    campaign_id: int,
    draw_id: int,
    winners_data: list[dict[str, Any]] | None = None,
) -> NotificationDelivery | None:
    """Durably enqueue a global winner broadcast job for a completed campaign draw.

    Safe & idempotent:
    - Enforced by unique constraint on NotificationDelivery.idempotency_key
      (key = f"campaign:{campaign_id}:winner_broadcast").
    - If already queued, returns existing delivery record.
    - If campaign does not have winner_broadcast_enabled, skips silently.
    """
    campaign = db.get(Campaign, campaign_id)
    if not campaign or not getattr(campaign, "winner_broadcast_enabled", False):
        logger.info(
            "campaign_winner_broadcast_skip: campaign_id=%d enabled=%s",
            campaign_id,
            getattr(campaign, "winner_broadcast_enabled", False) if campaign else False,
        )
        return None

    idempotency_key = f"campaign:{campaign_id}:winner_broadcast"

    # Fast check if already enqueued
    existing = db.scalar(
        select(NotificationDelivery).where(NotificationDelivery.idempotency_key == idempotency_key)
    )
    if existing:
        logger.info(
            "campaign_winner_broadcast_already_exists: campaign_id=%d delivery_id=%d status=%s",
            campaign_id,
            existing.id,
            existing.status,
        )
        return existing

    # Prepare structured winner payload
    winners_payload: list[dict[str, Any]] = []
    if winners_data:
        for w in winners_data:
            user = db.get(User, w.get("user_id"))
            prize = db.get(CampaignPrize, w.get("prize_id"))
            winners_payload.append({
                "user_id": w.get("user_id"),
                "first_name": user.first_name if user else None,
                "username": user.username if user else None,
                "prize_title": prize.prize_title if prize else (w.get("prize_title") or "Prize"),
                "winning_ticket_number": w.get("winning_ticket_number"),
            })
    else:
        db_winners = list(
            db.scalars(
                select(CampaignWinner)
                .where(CampaignWinner.campaign_id == campaign_id, CampaignWinner.draw_id == draw_id)
                .order_by(CampaignWinner.id.asc())
            )
        )
        for w in db_winners:
            user = db.get(User, w.user_id)
            prize = db.get(CampaignPrize, w.prize_id)
            winners_payload.append({
                "user_id": w.user_id,
                "first_name": user.first_name if user else None,
                "username": user.username if user else None,
                "prize_title": prize.prize_title if prize else "Prize",
                "winning_ticket_number": w.winning_ticket_number,
            })

    payload = {
        "campaign_id": campaign_id,
        "campaign_title": campaign.title,
        "draw_id": draw_id,
        "winners": winners_payload,
        "last_user_id": 0,
        "sent_count": 0,
        "fail_count": 0,
    }

    now = utc_now()
    delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST,
        channel=CAMPAIGN_BROADCAST_CHANNEL,
        recipient="all_eligible_users",
        status="PENDING",
        idempotency_key=idempotency_key,
        payload=payload,
        created_at=now,
    )

    try:
        sp = db.begin_nested()
        db.add(delivery)
        sp.commit()
        db.commit()

        # Audit log for broadcast enqueued
        audit = AuditLog(
            actor_type="system",
            actor_id=f"campaign:{campaign_id}",
            event_type="CAMPAIGN_WINNER_BROADCAST_ENQUEUED",
            details={
                "campaign_id": campaign_id,
                "draw_id": draw_id,
                "winners_count": len(winners_payload),
                "delivery_id": delivery.id,
            },
            created_at=now,
        )
        db.add(audit)
        db.commit()

        logger.info(
            "campaign_winner_broadcast_enqueued: campaign_id=%d draw_id=%d delivery_id=%d",
            campaign_id,
            draw_id,
            delivery.id,
        )
        return delivery
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(NotificationDelivery).where(NotificationDelivery.idempotency_key == idempotency_key)
        )
        return existing
    except Exception as exc:
        db.rollback()
        logger.exception("Failed to enqueue campaign winner broadcast for campaign %s", campaign_id)
        raise exc


async def deliver_pending_campaign_broadcasts(
    db: Session,
    sender: Any,
    settings: Settings,
) -> int:
    """Background delivery worker for pending campaign winner broadcasts.

    Reliability guarantees:
    - Atomically claims 1 pending/reclaimable broadcast record.
    - Checkpoints delivery progress (last_user_id, sent_count, fail_count) every
      CHECKPOINT_INTERVAL users so worker crashes resume without duplicate sends.
    - Paces delivery with BROADCAST_PACING_SECONDS (0.04s) to adhere to Telegram limits.
    - Captures errors per-user (e.g. user blocked bot) without aborting the broadcast.
    - Isolated from campaign and draw records (draw remains COMPLETED and DRAWN).
    """
    if sender is None:
        return 0

    now = utc_now()
    stale_threshold = now - timedelta(minutes=5)

    candidate_id = db.scalar(
        select(NotificationDelivery.id)
        .where(
            NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST,
            NotificationDelivery.channel == CAMPAIGN_BROADCAST_CHANNEL,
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
        .order_by(NotificationDelivery.id.asc())
        .limit(1)
    )

    if not candidate_id:
        return 0

    # Atomic claim
    claim_result = db.execute(
        update(NotificationDelivery)
        .where(
            NotificationDelivery.id == candidate_id,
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
        return 0

    delivery = db.get(NotificationDelivery, candidate_id)
    if not delivery:
        return 0

    payload = dict(delivery.payload or {})
    campaign_id = payload.get("campaign_id")
    campaign_title = str(payload.get("campaign_title") or "Campaign")
    winners = payload.get("winners") or []
    last_user_id = int(payload.get("last_user_id") or 0)
    sent_count = int(payload.get("sent_count") or 0)
    fail_count = int(payload.get("fail_count") or 0)

    # Log broadcast started
    try:
        audit = AuditLog(
            actor_type="system",
            actor_id=f"campaign:{campaign_id}",
            event_type="CAMPAIGN_WINNER_BROADCAST_STARTED",
            details={
                "campaign_id": campaign_id,
                "delivery_id": delivery.id,
                "attempt": delivery.attempts,
                "resumed_from_user_id": last_user_id,
            },
            created_at=utc_now(),
        )
        db.add(audit)
        db.commit()
    except Exception:
        db.rollback()

    # Pre-render localized templates (O(1) message formatting)
    text_ar = t_campaign_winner_broadcast("ar", campaign_title, winners)
    text_en = t_campaign_winner_broadcast("en", campaign_title, winners)

    try:
        # Query eligible recipients whose telegram_user_id > last_user_id
        recipients_stmt = (
            select(User.telegram_user_id, User.language_code)
            .where(
                User.telegram_user_id.is_not(None),
                User.telegram_user_id > last_user_id,
            )
            .order_by(User.telegram_user_id.asc())
            .distinct()
        )
        recipients = list(db.execute(recipients_stmt).all())

        users_since_checkpoint = 0
        last_send_error: str | None = None
        for row in recipients:
            target_id = int(row[0])
            user_lang = row[1]
            message_text = text_ar if resolve_lang(user_lang) == "ar" else text_en

            try:
                await asyncio.to_thread(sender.send_message, target_id, message_text)
                sent_count += 1
            except Exception as send_err:
                logger.debug(
                    "campaign_broadcast_send_failed: target_id=%s exc=%s",
                    target_id,
                    send_err,
                )
                fail_count += 1
                last_send_error = str(send_err)

            last_user_id = target_id
            users_since_checkpoint += 1

            # Checkpoint progress periodically
            if users_since_checkpoint >= CHECKPOINT_INTERVAL:
                payload["last_user_id"] = last_user_id
                payload["sent_count"] = sent_count
                payload["fail_count"] = fail_count
                delivery.payload = payload
                db.commit()
                users_since_checkpoint = 0

            # Pacing sleep
            await asyncio.sleep(BROADCAST_PACING_SECONDS)

        # Mark completed or failed based on results
        finish_now = utc_now()
        payload["last_user_id"] = last_user_id
        payload["sent_count"] = sent_count
        payload["fail_count"] = fail_count
        payload["total_recipients"] = sent_count + fail_count
        delivery.payload = payload

        if sent_count == 0 and fail_count > 0:
            delivery.status = "FAILED"
            delivery.last_error = f"Broadcast failed: {last_send_error}" if last_send_error else "All send attempts failed"
            db.commit()

            audit = AuditLog(
                actor_type="system",
                actor_id=f"campaign:{campaign_id}",
                event_type="CAMPAIGN_WINNER_BROADCAST_FAILED",
                details={
                    "campaign_id": campaign_id,
                    "delivery_id": delivery.id,
                    "sent_count": sent_count,
                    "fail_count": fail_count,
                    "error": delivery.last_error,
                },
                created_at=finish_now,
            )
            db.add(audit)
            db.commit()

            logger.warning(
                "campaign_winner_broadcast_total_failure: campaign_id=%s fail_count=%d error=%s",
                campaign_id,
                fail_count,
                delivery.last_error,
            )
            return 0

        delivery.status = "SENT"
        delivery.sent_at = finish_now
        delivery.last_error = None
        db.commit()

        # Audit log for broadcast completed
        audit = AuditLog(
            actor_type="system",
            actor_id=f"campaign:{campaign_id}",
            event_type="CAMPAIGN_WINNER_BROADCAST_COMPLETED",
            details={
                "campaign_id": campaign_id,
                "delivery_id": delivery.id,
                "sent_count": sent_count,
                "fail_count": fail_count,
                "total_recipients": sent_count + fail_count,
            },
            created_at=finish_now,
        )
        db.add(audit)
        db.commit()

        logger.info(
            "campaign_winner_broadcast_completed: campaign_id=%s sent=%d failed=%d total=%d",
            campaign_id,
            sent_count,
            fail_count,
            sent_count + fail_count,
        )
        return 1

    except Exception as exc:
        db.rollback()
        logger.exception("campaign_winner_broadcast_failed: delivery_id=%d", delivery.id)
        try:
            delivery = db.get(NotificationDelivery, candidate_id)
            if delivery:
                payload["last_user_id"] = last_user_id
                payload["sent_count"] = sent_count
                payload["fail_count"] = fail_count
                delivery.payload = payload
                delivery.status = "FAILED"
                delivery.last_error = str(exc)[:1000]
                db.commit()

                audit = AuditLog(
                    actor_type="system",
                    actor_id=f"campaign:{campaign_id}",
                    event_type="CAMPAIGN_WINNER_BROADCAST_FAILED",
                    details={
                        "campaign_id": campaign_id,
                        "delivery_id": delivery.id,
                        "error": str(exc)[:500],
                        "sent_count": sent_count,
                        "fail_count": fail_count,
                    },
                    created_at=utc_now(),
                )
                db.add(audit)
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to record broadcast failure state for delivery %d", candidate_id)

        return 0


def recover_missing_campaign_broadcasts(db: Session) -> int:
    """Recovery watchdog: enqueues missing broadcast jobs for DRAWN campaigns.

    Handles the rare crash window where Stage 2 committed, but the server crashed
    before the broadcast outbox row was enqueued.
    """
    candidates = list(
        db.scalars(
            select(Campaign).where(
                Campaign.status == "DRAWN",
                Campaign.winner_broadcast_enabled == True,
            )
        )
    )

    enqueued_count = 0
    for camp in candidates:
        if not camp.draw or camp.draw.status != "COMPLETED":
            continue

        idempotency_key = f"campaign:{camp.id}:winner_broadcast"
        already_queued = db.scalar(
            select(NotificationDelivery.id).where(
                NotificationDelivery.idempotency_key == idempotency_key
            )
        )
        if already_queued:
            continue

        try:
            enqueue_campaign_winner_broadcast(db, camp.id, camp.draw.id)
            enqueued_count += 1
            logger.info("recovered_missing_campaign_broadcast: campaign_id=%d", camp.id)
        except Exception:
            logger.exception("Failed recovering broadcast for campaign %d", camp.id)

    return enqueued_count
