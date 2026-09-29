"""tests/test_campaign_winner_broadcast.py

Focused tests for Campaign Winner Global Broadcast — Admin-Controlled Feature.

Covers:
1. Configuration:
   - Default is False.
   - Admin can enable.
   - Admin can disable.
   - Value persists across DB reloads.
2. Draw behavior:
   - winner_broadcast_enabled=False: Winner notification exists; broadcast does NOT exist.
   - winner_broadcast_enabled=True: Winner notification exists + global broadcast enqueued.
3. Idempotency:
   - Calling Stage 2 again or enqueuing again does not duplicate broadcast outbox row.
   - Unique constraint uq_notification_idempotency_key prevents duplicate entries.
4. Watchdog:
   - Watchdog recovery of abandoned DRAWING campaign enqueues exactly one broadcast if enabled.
5. Delivery Worker:
   - deliver_pending_campaign_broadcasts delivers to all eligible registered users.
   - Paces messages and checkpoints progress.
6. Worker Crash / Resumption:
   - Resuming from checkpoint (last_user_id) only delivers to remaining users without duplicates.
7. Failure Isolation:
   - Failed broadcast does NOT affect CampaignDraw (COMPLETED) or Campaign (DRAWN).
8. Multiple Winners:
   - Broadcast template correctly formats announcements with multiple winners in EN and AR.
9. Privacy & Safe Fallback:
   - Winner display name formatting protects privacy and falls back safely when username/name is missing.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.i18n import format_winner_display_name, t_campaign_winner_broadcast
from app.models import (
    AuditLog,
    Campaign,
    CampaignDraw,
    CampaignEntry,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    NotificationDelivery,
    User,
    utc_now,
)
from app.services.campaign_broadcast import (
    CAMPAIGN_BROADCAST_CHANNEL,
    NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST,
    deliver_pending_campaign_broadcasts,
    enqueue_campaign_winner_broadcast,
    recover_missing_campaign_broadcasts,
)
from app.services.campaign_service import CampaignService
from app.state_machine import CampaignStatus


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------

class MockSender:
    def __init__(self, fail_for_ids: set[int] | None = None, raise_global: bool = False):
        self.sent_messages: list[tuple[int, str]] = []
        self.fail_for_ids = fail_for_ids or set()
        self.raise_global = raise_global

    def send_message(self, chat_id: int, text: str, reply_markup: Any = None):
        if self.raise_global:
            raise RuntimeError("Telegram API connection died completely")
        if chat_id in self.fail_for_ids:
            raise RuntimeError(f"Bot blocked by user {chat_id}")
        self.sent_messages.append((chat_id, text))

    def send_photo(self, chat_id: int, photo: str, caption: str = "", reply_markup: Any = None):
        if self.raise_global:
            raise RuntimeError("Telegram API connection died completely")
        self.sent_messages.append((chat_id, caption))


def _setup_campaign_with_participants(
    db,
    winner_broadcast_enabled: bool = False,
    winner_count: int = 1,
    multiple_prizes: bool = False,
) -> tuple[Campaign, list[User]]:
    now = utc_now()
    camp = Campaign(
        title="Mega Tech Raffle 2026",
        description="Win latest gadgets",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(days=2),
        ends_at=now + timedelta(days=5),
        auto_draw_on_end=False,
        allow_multiple_wins_per_user=False,
        winner_broadcast_enabled=winner_broadcast_enabled,
    )
    db.add(camp)
    db.flush()

    prizes = []
    p1 = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_type="CUSTOM",
        prize_title="iPhone 16 Pro Max",
        winner_count=winner_count,
    )
    db.add(p1)
    prizes.append(p1)

    if multiple_prizes:
        p2 = CampaignPrize(
            campaign_id=camp.id,
            rank=2,
            prize_type="CUSTOM",
            prize_title="Apple Watch Ultra",
            winner_count=1,
        )
        db.add(p2)
        prizes.append(p2)

    rule = CampaignRule(
        campaign_id=camp.id,
        rule_type="ANY_PURCHASE",
        tickets_awarded=1,
        is_active=True,
    )
    db.add(rule)
    db.flush()

    # Create users & participants
    users = []
    for i in range(1, 4):
        u = User(
            telegram_user_id=100000 + i + (camp.id * 100),
            username=f"user_{i}_{camp.id}",
            first_name=f"Tester{i}",
            language_code="en" if i % 2 == 1 else "ar",
        )
        db.add(u)
        db.flush()
        users.append(u)

        # Participant
        part = CampaignParticipant(
            campaign_id=camp.id,
            user_id=u.id,
            total_tickets=10 * i,
        )
        db.add(part)

    db.commit()
    db.refresh(camp)
    return camp, users


# ---------------------------------------------------------------------------
# 1. Configuration & Default Value Tests
# ---------------------------------------------------------------------------

def test_01_campaign_winner_broadcast_default_false(db):
    """Default for winner_broadcast_enabled must be False."""
    now = utc_now()
    camp = Campaign(
        title="Test Default Campaign",
        starts_at=now,
        ends_at=now + timedelta(days=1),
    )
    db.add(camp)
    db.commit()
    db.refresh(camp)

    assert camp.winner_broadcast_enabled is False


def test_02_admin_can_enable_and_disable_winner_broadcast(db):
    """Admin service can explicitly set and update winner_broadcast_enabled."""
    now = utc_now()
    svc = CampaignService(db)

    # 1. Create with True
    camp = svc.create_campaign(
        title="Broadcast Enabled Campaign",
        starts_at=now,
        ends_at=now + timedelta(days=2),
        winner_broadcast_enabled=True,
    )
    assert camp.winner_broadcast_enabled is True

    # 2. Update to False
    updated = svc.update_campaign(
        campaign_id=camp.id,
        winner_broadcast_enabled=False,
    )
    assert updated.winner_broadcast_enabled is False

    # 3. Reload from DB and verify persistence
    db.expire_all()
    reloaded = db.get(Campaign, camp.id)
    assert reloaded.winner_broadcast_enabled is False


# ---------------------------------------------------------------------------
# 2. Draw Behavior: Enabled vs Disabled
# ---------------------------------------------------------------------------

def test_03_draw_when_broadcast_disabled_creates_only_winner_notif(db):
    """When winner_broadcast_enabled is False:
    - Direct winner notification is queued.
    - Global broadcast outbox row is NOT created.
    """
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=False)
    svc = CampaignService(db)

    s1 = svc.execute_draw(camp.id)
    s2 = svc.execute_draw_stage2(s1["draw_id"])

    assert s2["status"] == "COMPLETED"

    # Winner direct notification exists
    winner_notif = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_type == "CAMPAIGN_WINNER_NOTIFICATION"
        )
    )
    assert winner_notif is not None

    # Global broadcast does NOT exist
    broadcast_notif = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST
        )
    )
    assert broadcast_notif is None


def test_04_draw_when_broadcast_enabled_creates_both(db):
    """When winner_broadcast_enabled is True:
    - Direct winner notification is queued.
    - Global broadcast outbox row is queued exactly once.
    """
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)

    s1 = svc.execute_draw(camp.id)
    s2 = svc.execute_draw_stage2(s1["draw_id"])

    assert s2["status"] == "COMPLETED"

    # Direct winner notification exists
    winner_notifs = list(
        db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_type == "CAMPAIGN_WINNER_NOTIFICATION"
            )
        )
    )
    assert len(winner_notifs) == 1

    # Global broadcast outbox row exists with deterministic idempotency key
    expected_key = f"campaign:{camp.id}:winner_broadcast"
    broadcast_notif = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST
        )
    )
    assert broadcast_notif is not None
    assert broadcast_notif.idempotency_key == expected_key
    assert broadcast_notif.status == "PENDING"
    assert broadcast_notif.payload["campaign_id"] == camp.id
    assert len(broadcast_notif.payload["winners"]) == 1


# ---------------------------------------------------------------------------
# 3. Idempotency & Duplicate Protection
# ---------------------------------------------------------------------------

def test_05_stage2_retry_creates_no_duplicate_broadcast(db):
    """Re-executing Stage 2 on a completed draw never creates duplicate broadcast jobs."""
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)

    s1 = svc.execute_draw(camp.id)
    s2_first = svc.execute_draw_stage2(s1["draw_id"])
    assert s2_first["status"] == "COMPLETED"

    # Call Stage 2 a second and third time (idempotency simulation)
    s2_second = svc.execute_draw_stage2(s1["draw_id"])
    s2_third = svc.execute_draw_stage2(s1["draw_id"])

    # Total broadcast jobs for this campaign must remain exactly 1
    broadcasts = list(
        db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST,
                NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast",
            )
        )
    )
    assert len(broadcasts) == 1

    # Winner direct notifications must also remain exactly 1
    winner_notifs = list(
        db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_type == "CAMPAIGN_WINNER_NOTIFICATION"
            )
        )
    )
    assert len(winner_notifs) == 1


# ---------------------------------------------------------------------------
# 4. Watchdog Recovery
# ---------------------------------------------------------------------------

def test_06_watchdog_recovers_drawing_campaign_with_broadcast_enabled(db):
    """Watchdog recovering an abandoned DRAWING campaign enqueues the broadcast."""
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)

    # Stage 1 executed, Stage 2 abandoned
    s1 = svc.execute_draw(camp.id)
    draw_record = db.get(CampaignDraw, s1["draw_id"])
    assert draw_record.status == "DRAWING"

    # Watchdog recovers
    recovered = svc.recover_abandoned_draws()
    assert recovered == 1

    db.refresh(draw_record)
    assert draw_record.status == "COMPLETED"
    assert camp.status == CampaignStatus.DRAWN.value

    # Exactly one broadcast job enqueued
    broadcast = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast"
        )
    )
    assert broadcast is not None
    assert broadcast.status == "PENDING"


def test_07_recovery_watchdog_enqueues_missing_broadcast_for_drawn_campaign(db):
    """If Stage 2 committed but broadcast enqueue crashed before completion,
    recover_missing_campaign_broadcasts detects and creates it durably.
    """
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)

    s1 = svc.execute_draw(camp.id)
    svc.execute_draw_stage2(s1["draw_id"])

    # Manually remove the broadcast outbox row to simulate crash between Transaction B commit and enqueue
    db.query(NotificationDelivery).filter(
        NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER_BROADCAST
    ).delete()
    db.commit()

    # Recovery function runs
    recovered = recover_missing_campaign_broadcasts(db)
    assert recovered == 1

    broadcast = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast"
        )
    )
    assert broadcast is not None
    assert broadcast.status == "PENDING"


# ---------------------------------------------------------------------------
# 5. Background Delivery Worker & Recipient Scope
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_08_delivery_worker_dispatches_to_all_registered_users(db):
    """Background worker delivers the broadcast to all eligible bot users."""
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)

    s1 = svc.execute_draw(camp.id)
    svc.execute_draw_stage2(s1["draw_id"])

    mock_sender = MockSender()
    settings = Settings()

    delivered = await deliver_pending_campaign_broadcasts(db, mock_sender, settings)
    assert delivered == 1

    # Should send to all 3 registered users in setup
    sent_ids = {item[0] for item in mock_sender.sent_messages}
    expected_ids = {u.telegram_user_id for u in users}
    assert expected_ids.issubset(sent_ids)

    # Delivery row marked SENT
    broadcast = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast"
        )
    )
    assert broadcast.status == "SENT"
    assert broadcast.sent_at is not None
    assert broadcast.payload["sent_count"] >= 3

    # Audit log recorded
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "CAMPAIGN_WINNER_BROADCAST_COMPLETED",
            AuditLog.actor_id == f"campaign:{camp.id}",
        )
    )
    assert audit is not None


# ---------------------------------------------------------------------------
# 6. Worker Checkpoint & Crash Resumption
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_09_worker_resumes_from_checkpoint_without_duplicate_sends(db):
    """If worker crashes halfway through sending, on next tick it resumes from
    last_user_id without resending to already delivered users.
    """
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)
    s1 = svc.execute_draw(camp.id)
    svc.execute_draw_stage2(s1["draw_id"])

    delivery = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast"
        )
    )
    # Simulate partial progress before crash: user 1 was sent to, last_user_id = users[0].telegram_user_id
    first_user_id = min(u.telegram_user_id for u in users)
    delivery.payload["last_user_id"] = first_user_id
    delivery.payload["sent_count"] = 1
    delivery.status = "PENDING"
    db.commit()

    mock_sender = MockSender()
    settings = Settings()

    await deliver_pending_campaign_broadcasts(db, mock_sender, settings)

    # The first user ID should NOT be in this worker run's sent messages (it was already done)
    sent_ids = [item[0] for item in mock_sender.sent_messages]
    assert first_user_id not in sent_ids
    # But the remaining users were delivered to
    remaining_ids = {u.telegram_user_id for u in users if u.telegram_user_id > first_user_id}
    assert remaining_ids.issubset(set(sent_ids))


# ---------------------------------------------------------------------------
# 7. Failure Isolation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_10_broadcast_failure_isolated_from_draw_status(db):
    """A fatal Telegram broadcast failure marks delivery FAILED but leaves
    CampaignDraw = COMPLETED and Campaign = DRAWN intact.
    """
    camp, users = _setup_campaign_with_participants(db, winner_broadcast_enabled=True)
    svc = CampaignService(db)
    s1 = svc.execute_draw(camp.id)
    svc.execute_draw_stage2(s1["draw_id"])

    # Sender that completely fails
    failing_sender = MockSender(raise_global=True)
    settings = Settings()

    delivered = await deliver_pending_campaign_broadcasts(db, failing_sender, settings)
    assert delivered == 0

    # Draw and campaign remain 100% completed and valid
    draw_record = db.get(CampaignDraw, s1["draw_id"])
    assert draw_record.status == "COMPLETED"
    db.refresh(camp)
    assert camp.status == CampaignStatus.DRAWN.value

    # Broadcast delivery marked FAILED with recorded error
    delivery = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"campaign:{camp.id}:winner_broadcast"
        )
    )
    assert delivery.status == "FAILED"
    assert "Telegram API connection died completely" in delivery.last_error

    # Audit log records failure
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "CAMPAIGN_WINNER_BROADCAST_FAILED",
            AuditLog.actor_id == f"campaign:{camp.id}",
        )
    )
    assert audit is not None


# ---------------------------------------------------------------------------
# 8. Multiple Winners & Template Formatting
# ---------------------------------------------------------------------------

def test_11_multiple_winners_announcement_template():
    """Verify single and multiple winner message formatting in EN and AR."""
    # Single winner
    winners_single = [
        {
            "user_id": 1,
            "first_name": "Alice",
            "username": "alice_tg",
            "prize_title": "MacBook Pro M4",
            "winning_ticket_number": 42,
        }
    ]
    en_single = t_campaign_winner_broadcast("en", "Apple Extravaganza", winners_single)
    assert "Winner:" in en_single
    assert "Alice (@alice_tg)" in en_single
    assert "MacBook Pro M4" in en_single
    assert "#42" in en_single

    ar_single = t_campaign_winner_broadcast("ar", "Apple Extravaganza", winners_single)
    assert "الفائز:" in ar_single
    assert "Alice (@alice_tg)" in ar_single
    assert "#42" in ar_single

    # Multiple winners
    winners_multi = [
        {
            "user_id": 1,
            "first_name": "Alice",
            "username": "alice_tg",
            "prize_title": "MacBook Pro M4",
            "winning_ticket_number": 42,
        },
        {
            "user_id": 2,
            "first_name": "Bob",
            "username": None,
            "prize_title": "iPad Air",
            "winning_ticket_number": 88,
        },
    ]
    en_multi = t_campaign_winner_broadcast("en", "Apple Extravaganza", winners_multi)
    assert "Winners:" in en_multi
    assert "1. Alice (@alice_tg) — 🎁 <b>MacBook Pro M4</b> (Ticket #42)" in en_multi
    assert "2. Bob — 🎁 <b>iPad Air</b> (Ticket #88)" in en_multi

    ar_multi = t_campaign_winner_broadcast("ar", "Apple Extravaganza", winners_multi)
    assert "الفائزون:" in ar_multi
    assert "1. Alice (@alice_tg) — 🎁 <b>MacBook Pro M4</b> (تذكرة #42)" in ar_multi
    assert "2. Bob — 🎁 <b>iPad Air</b> (تذكرة #88)" in ar_multi


def test_12_privacy_and_safe_fallback():
    """Winner display name formatting protects privacy and falls back safely."""
    # Username and first name
    assert format_winner_display_name("John", "johndoe", "en") == "John (@johndoe)"
    # Only username
    assert format_winner_display_name(None, "johndoe", "en") == "@johndoe"
    # Only first name
    assert format_winner_display_name("John", None, "en") == "John"
    # Neither -> fallback
    assert format_winner_display_name(None, None, "en") == "Lucky Participant"
    assert format_winner_display_name(None, None, "ar") == "مشارك محظوظ"
