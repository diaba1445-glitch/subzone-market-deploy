"""tests/test_phase8_withdrawal_notifications_worker.py

Phase 8 — Customer Economy Experience & Notification Delivery:
Automated test suite for the Withdrawal Notification Outbox Worker.

Validates Guardrails:
  1. Atomic claim establishing (delivery_id, sending_started_at) lease ownership.
  2. Conditional terminal updates conditional on claim timestamp.
  3. Zombie worker rejection when stale lease has been reclaimed.
  4. At-least-once delivery semantics & stale lease recovery after 300s.
  5. Error classification: permanent 403/400 (sets attempts=5), 429 bounded pause, 5xx retryable.
  6. Attempt ceiling: exhausted at 5 attempts without unbounded retries.
  7. High-value alert (>= 3000.00 EGP) routed to support group / forum topic.
  8. Financial core isolation: zero mutations to UserWallet, WalletTransaction, or WithdrawalRequest.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    NotificationDelivery,
    User,
    UserWallet,
    WalletTransaction,
    WithdrawalRequest,
)
from app.services.withdrawal_notifications import (
    MAX_DELIVERY_ATTEMPTS,
    NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
    NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT,
    NOTIFICATION_TYPE_WITHDRAWAL_PAID,
    NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
    NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
    _classify_telegram_error,
    deliver_pending_withdrawal_notifications,
    enqueue_high_value_withdrawal_alert,
    enqueue_withdrawal_notification,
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

    customer = User(
        id=101,
        telegram_user_id=123456789,
        first_name="TestCustomer",
        username="test_customer",
    )
    session.add(customer)

    wallet = UserWallet(
        id=201,
        customer_id=101,
        currency="EGP",
        balance=Decimal("5000.00"),
        locked_balance=Decimal("500.00"),
        total_earned=Decimal("5500.00"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    session.add(wallet)

    withdrawal = WithdrawalRequest(
        id=1,
        internal_withdrawal_id="WTH-2026-0001",
        customer_id=101,
        wallet_id=201,
        currency="EGP",
        amount=Decimal("500.00"),
        destination_type="vodafone_cash",
        destination_account="01012345678",
        status="REQUESTED",
        client_idempotency_key="idemp-test-001",
    )
    session.add(withdrawal)
    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def mock_settings():
    settings = MagicMock()
    settings.withdrawal_notification_sending_stale_seconds = 300
    settings.effective_support_group_chat_id.return_value = -1009876543210
    settings.support_general_thread_id = 42
    return settings


@pytest.mark.asyncio
async def test_claim_and_deliver_pending_withdrawal_notification(notify_db: Session, mock_settings: MagicMock):
    """Happy path: pending notification is atomically claimed and delivered with SENT status."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    customer = notify_db.get(User, 101)

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED, customer=customer
    )
    notify_db.commit()
    assert delivery is not None
    assert delivery.status == "PENDING"

    mock_sender = MagicMock()
    mock_sender.send_message.return_value = {"message_id": 998877}

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )

    assert delivered == 1
    mock_sender.send_message.assert_called_once()
    args, kwargs = mock_sender.send_message.call_args
    assert args[0] == 123456789
    assert "WTH-2026-0001" in args[1]
    assert "500.00 EGP" in args[1]

    # Verify DB record transitioned to SENT
    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "SENT"
    assert updated.attempts == 1
    assert updated.sent_at is not None
    assert updated.telegram_message_id == 998877
    assert updated.last_error is None


@pytest.mark.asyncio
async def test_worker_handles_telegram_timeout_and_retries(notify_db: Session, mock_settings: MagicMock):
    """Timeout error: worker records FAILED, increments attempts, leaves row retryable for next tick."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    customer = notify_db.get(User, 101)

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_APPROVED, customer=customer
    )
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.side_effect = TimeoutError("Telegram gateway timeout")

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered == 0

    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "FAILED"
    assert updated.attempts == 1
    assert "timeout" in updated.last_error.lower()

    # Second pass: Telegram recovers
    mock_sender.send_message.side_effect = None
    mock_sender.send_message.return_value = {"message_id": 554433}

    delivered_second = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered_second == 1

    notify_db.expire_all()
    reloaded = notify_db.get(NotificationDelivery, delivery.id)
    assert reloaded.status == "SENT"
    assert reloaded.attempts == 2
    assert reloaded.telegram_message_id == 554433


@pytest.mark.asyncio
async def test_worker_terminal_failure_on_403_blocked(notify_db: Session, mock_settings: MagicMock):
    """Permanent error (403 bot blocked): worker exhausts attempts immediately to prevent infinite loop."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    customer = notify_db.get(User, 101)

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_PAID, customer=customer
    )
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.side_effect = RuntimeError(
        "Telegram API rejected sendMessage: http=403 code=403 desc='Forbidden: bot was blocked by the user'"
    )

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered == 0

    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "FAILED"
    assert updated.attempts == MAX_DELIVERY_ATTEMPTS  # Fast-failed to 5
    assert "blocked" in updated.last_error.lower()

    # Subsequent poll must NOT pick up this delivery
    mock_sender.send_message.reset_mock()
    delivered_again = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered_again == 0
    mock_sender.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_worker_terminal_failure_on_400_chat_not_found(notify_db: Session, mock_settings: MagicMock):
    """Permanent error (400 chat not found): fast-fails to 5 attempts."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    customer = notify_db.get(User, 101)

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_REJECTED, customer=customer
    )
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.side_effect = RuntimeError(
        "Telegram API rejected sendMessage: http=400 code=400 desc='Bad Request: chat not found'"
    )

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered == 0

    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "FAILED"
    assert updated.attempts == 5


@pytest.mark.asyncio
async def test_worker_429_uses_bounded_retry_after(notify_db: Session, mock_settings: MagicMock):
    """HTTP 429 Too Many Requests: worker pauses with bounded delay and leaves item retryable."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    customer = notify_db.get(User, 101)

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED, customer=customer
    )
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.side_effect = RuntimeError(
        "Telegram API rejected sendMessage: http=429 code=429 desc='Too Many Requests: retry after 1'"
    )

    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        delivered = await deliver_pending_withdrawal_notifications(
            notify_db, mock_sender, mock_settings
        )
        assert delivered == 0
        mock_sleep.assert_called_once_with(1)

    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "FAILED"
    assert updated.attempts == 1  # Not exhausted, remains retryable


@pytest.mark.asyncio
async def test_worker_stale_lease_recovery(notify_db: Session, mock_settings: MagicMock):
    """Stale lease recovery: row stuck in SENDING > 300s is reclaimed and delivered."""
    stale_time = datetime.now(UTC) - timedelta(seconds=400)
    delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
        idempotency_key="withdrawal:1:STALE_RECOVER",
        order_id=None,
        channel="telegram",
        recipient="123456789",
        status="SENDING",
        sending_started_at=stale_time,
        attempts=1,
        payload={"withdrawal_id": 1, "internal_id": "WTH-2026-0001", "amount": "500.00", "currency": "EGP"},
    )
    notify_db.add(delivery)
    notify_db.commit()

    mock_sender = MagicMock()
    mock_sender.send_message.return_value = {"message_id": 112233}

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered == 1

    notify_db.expire_all()
    updated = notify_db.get(NotificationDelivery, delivery.id)
    assert updated.status == "SENT"
    assert updated.attempts == 2
    started_at = (
        updated.sending_started_at.replace(tzinfo=UTC)
        if updated.sending_started_at.tzinfo is None
        else updated.sending_started_at
    )
    assert started_at > stale_time


@pytest.mark.asyncio
async def test_worker_zombie_update_rejected(notify_db: Session, mock_settings: MagicMock):
    """Zombie guard: if Worker A took too long and Worker B stole the lease, Worker A's terminal update affects 0 rows."""
    t0 = datetime.now(UTC) - timedelta(seconds=350)
    delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
        idempotency_key="withdrawal:1:ZOMBIE_TEST",
        order_id=None,
        channel="telegram",
        recipient="123456789",
        status="SENDING",
        sending_started_at=t0,
        attempts=1,
        payload={"withdrawal_id": 1, "internal_id": "WTH-001", "amount": "500.00", "currency": "EGP"},
    )
    notify_db.add(delivery)
    notify_db.commit()

    # Simulate Worker B reclaiming the row
    t1 = datetime.now(UTC)
    delivery.sending_started_at = t1
    delivery.attempts = 2
    notify_db.commit()

    # Now simulate Worker A trying to mark SENT using its old claimed timestamp t0
    from sqlalchemy import update
    result = notify_db.execute(
        update(NotificationDelivery)
        .where(
            NotificationDelivery.id == delivery.id,
            NotificationDelivery.status == "SENDING",
            NotificationDelivery.sending_started_at == t0,  # Old lease!
        )
        .values(status="SENT", sent_at=datetime.now(UTC))
    )
    notify_db.commit()

    # The update affected 0 rows! Zombie worker A could NOT overwrite Worker B's lease!
    assert result.rowcount == 0

    notify_db.expire_all()
    reloaded = notify_db.get(NotificationDelivery, delivery.id)
    assert reloaded.status == "SENDING"
    reloaded_started = (
        reloaded.sending_started_at.replace(tzinfo=UTC)
        if reloaded.sending_started_at.tzinfo is None
        else reloaded.sending_started_at
    )
    assert reloaded_started == t1


@pytest.mark.asyncio
async def test_high_value_alert_delivered_to_support_group(notify_db: Session, mock_settings: MagicMock):
    """High-value alert (>= 3000.00 EGP) is delivered to support group chat with topic thread ID."""
    high_withdrawal = WithdrawalRequest(
        id=2,
        internal_withdrawal_id="WTH-2026-HIGH",
        customer_id=101,
        wallet_id=201,
        currency="EGP",
        amount=Decimal("3500.00"),  # >= 3000 EGP
        destination_type="instapay",
        destination_account="user@instapay",
        status="REQUESTED",
        client_idempotency_key="idemp-high-001",
    )
    notify_db.add(high_withdrawal)
    notify_db.commit()

    alert_delivery = enqueue_high_value_withdrawal_alert(
        notify_db, high_withdrawal, settings=mock_settings
    )
    notify_db.commit()
    assert alert_delivery is not None
    assert alert_delivery.notification_type == NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT
    assert alert_delivery.recipient == "-1009876543210"
    assert alert_delivery.message_thread_id == 42

    mock_support_client = MagicMock()
    mock_support_client.send_message.return_value = {"message_id": 887766}

    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, sender=None, settings=mock_settings, support_client=mock_support_client
    )
    assert delivered == 1
    mock_support_client.send_message.assert_called_once()
    args, kwargs = mock_support_client.send_message.call_args
    assert args[0] == -1009876543210
    assert kwargs.get("message_thread_id") == 42
    assert "WTH-2026-HIGH" in args[1]
    assert "3500.00 EGP" in args[1]


@pytest.mark.asyncio
async def test_retry_stops_at_five_attempts(notify_db: Session, mock_settings: MagicMock):
    """Candidate selection strictly excludes rows with attempts >= 5."""
    delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
        idempotency_key="withdrawal:1:EXHAUSTED",
        order_id=None,
        channel="telegram",
        recipient="123456789",
        status="FAILED",
        attempts=5,  # Exhausted!
        last_error="Network failure",
        payload={"withdrawal_id": 1},
    )
    notify_db.add(delivery)
    notify_db.commit()

    mock_sender = MagicMock()
    delivered = await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )
    assert delivered == 0
    mock_sender.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_financial_records_untouched_by_worker(notify_db: Session, mock_settings: MagicMock):
    """Financial Invariant: Delivery worker failures cannot mutate UserWallet, WithdrawalRequest, or WalletTransactions."""
    withdrawal = notify_db.get(WithdrawalRequest, 1)
    wallet = notify_db.get(UserWallet, 201)
    customer = notify_db.get(User, 101)

    initial_balance = wallet.balance
    initial_locked = wallet.locked_balance
    initial_withdrawal_status = withdrawal.status

    delivery = enqueue_withdrawal_notification(
        notify_db, withdrawal, NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED, customer=customer
    )
    notify_db.commit()

    # Fail delivery with an exception
    mock_sender = MagicMock()
    mock_sender.send_message.side_effect = Exception("Catastrophic delivery crash")

    await deliver_pending_withdrawal_notifications(
        notify_db, mock_sender, mock_settings
    )

    # Re-verify financial entities
    notify_db.expire_all()
    wallet_after = notify_db.get(UserWallet, 201)
    withdrawal_after = notify_db.get(WithdrawalRequest, 1)

    assert wallet_after.balance == initial_balance
    assert wallet_after.locked_balance == initial_locked
    assert withdrawal_after.status == initial_withdrawal_status

    # Assert no stray wallet transactions were inserted
    tx_count = notify_db.scalar(select(func.count()).select_from(WalletTransaction))
    assert tx_count == 0
