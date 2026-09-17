"""tests/test_luck_notifications.py

Automated tests for Luck Event outbox notifications (Wallet Economy v2.7 — Phase 4).
Validates:
1. Enqueue in nested savepoint (db.begin_nested()).
2. Constraint discrimination: absorption of uq_notification_idempotency_key collision.
3. Unrelated IntegrityErrors are re-raised immediately.
4. Outer transaction remains viable after absorbed collision.
5. Outbox delivery worker, state transitions, atomic claim, and stale-SENDING recovery.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    CustomerTicket,
    CustomerTicketBalance,
    LuckEvent,
    LuckEventAttempt,
    NotificationDelivery,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.luck_notifications import (
    MAX_DELIVERY_ATTEMPTS,
    NOTIFICATION_TYPE_LUCK_WIN,
    _is_notification_idempotency_violation,
    deliver_pending_luck_notifications,
    enqueue_luck_win_notification,
)


@pytest.fixture
def notify_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    user = User(
        id=1,
        telegram_user_id=999888777,
        first_name="WinnerUser",
        username="winner_user",
    )
    session.add(user)

    event = LuckEvent(
        id=10,
        name="Ramadan Lucky Win",
        description="Win prizes",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("100.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("1000.00"),
        distributed_budget=Decimal("100.00"),
        winners_count=1,
    )
    session.add(event)
    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


def test_enqueue_luck_win_notification_success(notify_db: Session):
    user = notify_db.get(User, 1)
    attempt = LuckEventAttempt(
        attempt_id="550e8400-e29b-41d4-a716-446655440001",
        event_id=10,
        customer_id=user.id,
        wallet_id=1,
        currency="EGP",
        ticket_cost_snapshot=5,
        prize_amount_snapshot=Decimal("100.00"),
        probability_bps_snapshot=5000,
        tickets_burned=5,
        ticket_id=1,
        rng_roll=100,
        threshold=5000,
        is_win=True,
        prize_credited=Decimal("100.00"),
    )

    delivery = enqueue_luck_win_notification(notify_db, attempt, user)
    assert delivery is not None
    assert delivery.status == "PENDING"
    assert delivery.notification_type == NOTIFICATION_TYPE_LUCK_WIN
    assert delivery.idempotency_key == "luck_win:550e8400-e29b-41d4-a716-446655440001"
    assert delivery.recipient == str(user.telegram_user_id)
    assert delivery.payload["prize_amount"] == "100.00"
    assert delivery.payload["currency"] == "EGP"


def test_enqueue_idempotency_collision_absorbed(notify_db: Session):
    user = notify_db.get(User, 1)
    attempt = LuckEventAttempt(
        attempt_id="550e8400-e29b-41d4-a716-446655440002",
        event_id=10,
        customer_id=user.id,
        wallet_id=1,
        currency="EGP",
        ticket_cost_snapshot=5,
        prize_amount_snapshot=Decimal("100.00"),
        probability_bps_snapshot=5000,
        tickets_burned=5,
        ticket_id=2,
        rng_roll=100,
        threshold=5000,
        is_win=True,
        prize_credited=Decimal("100.00"),
    )

    # First enqueue
    first = enqueue_luck_win_notification(notify_db, attempt, user)
    assert first is not None
    notify_db.flush()

    # Second enqueue with identical attempt_id (expected idempotency collision)
    second = enqueue_luck_win_notification(notify_db, attempt, user)
    assert second is None  # absorbed cleanly

    # Verify outer transaction is still fully healthy and can commit
    notify_db.commit()

    rows = notify_db.scalars(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == "luck_win:550e8400-e29b-41d4-a716-446655440002"
        )
    ).all()
    assert len(rows) == 1


def test_unrelated_integrity_error_is_reraised(notify_db: Session, monkeypatch):
    user = notify_db.get(User, 1)
    attempt = LuckEventAttempt(
        attempt_id="550e8400-e29b-41d4-a716-446655440003",
        event_id=10,
        customer_id=user.id,
        wallet_id=1,
        currency="EGP",
        ticket_cost_snapshot=5,
        prize_amount_snapshot=Decimal("100.00"),
        probability_bps_snapshot=5000,
        tickets_burned=5,
        ticket_id=3,
        rng_roll=100,
        threshold=5000,
        is_win=True,
        prize_credited=Decimal("100.00"),
    )

    # Mock db.add to simulate an unrelated IntegrityError (e.g. FK failure or foreign constraint)
    def mock_add(obj):
        raise IntegrityError("FOREIGN KEY constraint failed", params={}, orig=Exception("FOREIGN KEY constraint failed"))

    monkeypatch.setattr(notify_db, "add", mock_add)

    with pytest.raises(IntegrityError) as exc_info:
        enqueue_luck_win_notification(notify_db, attempt, user)

    assert "FOREIGN KEY constraint failed" in str(exc_info.value)


def test_constraint_discrimination_helper():
    # 1. Expected constraint name in message
    exc_expected = IntegrityError(
        "UNIQUE constraint failed: notification_deliveries.idempotency_key",
        params={},
        orig=Exception("duplicate key value violates unique constraint \"uq_notification_idempotency_key\""),
    )
    assert _is_notification_idempotency_violation(exc_expected) is True

    # 2. Unrelated constraint violation
    exc_unrelated = IntegrityError(
        "FOREIGN KEY constraint failed",
        params={},
        orig=Exception("foreign key constraint \"fk_notification_order\" failed"),
    )
    assert _is_notification_idempotency_violation(exc_unrelated) is False


@pytest.mark.asyncio
async def test_deliver_pending_luck_notifications_flow(notify_db: Session):
    user = notify_db.get(User, 1)
    attempt = LuckEventAttempt(
        attempt_id="550e8400-e29b-41d4-a716-446655440004",
        event_id=10,
        customer_id=user.id,
        wallet_id=1,
        currency="EGP",
        ticket_cost_snapshot=5,
        prize_amount_snapshot=Decimal("100.00"),
        probability_bps_snapshot=5000,
        tickets_burned=5,
        ticket_id=4,
        rng_roll=100,
        threshold=5000,
        is_win=True,
        prize_credited=Decimal("100.00"),
    )

    enqueue_luck_win_notification(notify_db, attempt, user)
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.return_value = True

    settings = MagicMock()
    settings.purchase_notification_sending_stale_seconds = 120

    delivered = await deliver_pending_luck_notifications(notify_db, mock_sender, settings)
    assert delivered == 1
    assert mock_sender.send_message.called

    delivery = notify_db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == "luck_win:550e8400-e29b-41d4-a716-446655440004"
        )
    )
    assert delivery.status == "SENT"
    assert delivery.sent_at is not None
    assert delivery.attempts == 1


@pytest.mark.asyncio
async def test_stale_sending_recovery(notify_db: Session):
    # Insert a delivery stuck in SENDING for > 120 seconds
    stale_time = datetime.now(UTC) - timedelta(seconds=150)
    stuck_delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_LUCK_WIN,
        channel="telegram",
        recipient="999888777",
        idempotency_key="luck_win:stale-attempt-001",
        status="SENDING",
        sending_started_at=stale_time,
        attempts=1,
        payload={"prize_amount": "50.00", "currency": "EGP"},
    )
    notify_db.add(stuck_delivery)
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.return_value = True
    settings = MagicMock()
    settings.purchase_notification_sending_stale_seconds = 120

    delivered = await deliver_pending_luck_notifications(notify_db, mock_sender, settings)
    assert delivered == 1

    notify_db.refresh(stuck_delivery)
    assert stuck_delivery.status == "SENT"
    assert stuck_delivery.attempts == 2


@pytest.mark.asyncio
async def test_max_delivery_attempts_abandoned(notify_db: Session):
    # Insert delivery with MAX_DELIVERY_ATTEMPTS reached
    exhausted_delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_LUCK_WIN,
        channel="telegram",
        recipient="999888777",
        idempotency_key="luck_win:exhausted-attempt-001",
        status="FAILED",
        attempts=MAX_DELIVERY_ATTEMPTS,
        payload={"prize_amount": "50.00", "currency": "EGP"},
    )
    notify_db.add(exhausted_delivery)
    notify_db.commit()

    mock_sender = MagicMock()
    settings = MagicMock()
    settings.purchase_notification_sending_stale_seconds = 120

    delivered = await deliver_pending_luck_notifications(notify_db, mock_sender, settings)
    assert delivered == 0
    assert not mock_sender.send_message.called
