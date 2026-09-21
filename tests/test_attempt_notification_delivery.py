"""tests/test_attempt_notification_delivery.py

Tests for auto-creation of dedicated Forum Topics and delivery for:
1. Giveaway Ticket Attempt Notifications (topic: 🎟 Giveaway Attempts)
2. Luck Event Attempt Notifications (topic: 🎲 Luck Event Attempts)
"""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models import (
    Base,
    Category,
    Giveaway,
    GiveawayAttempt,
    GiveawayAttemptNotificationSettings,
    LuckAttemptNotificationSettings,
    LuckEvent,
    LuckEventAttempt,
    NotificationDelivery,
    Product,
    Provider,
    User,
)
from app.services.giveaway_notifications import (
    GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL,
    GIVEAWAY_TICKET_ATTEMPT,
    GiveawayAttemptNotificationSettingsService,
    deliver_pending_giveaway_attempt_notifications,
    enqueue_giveaway_attempt_notification,
)
from app.services.luck_notifications import (
    LUCK_ATTEMPT_NOTIFICATION_CHANNEL,
    NOTIFICATION_TYPE_LUCK_ATTEMPT,
    LuckAttemptNotificationSettingsService,
    deliver_pending_luck_attempt_notifications,
    enqueue_luck_attempt_notification,
)
from app.support_bot import SupportApiError


@pytest.fixture(scope="function")
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="function")
def db(engine):
    Session_ = sessionmaker(bind=engine)
    session = Session_()
    yield session
    session.close()


def _settings(support_chat_id: int = -1001234567890) -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="x",
        insightx_api_base_url="https://mock.api",
        support_chat_id=support_chat_id,
        support_group_chat_id=support_chat_id,
        support_general_thread_id=None,
        payment_gateway_webhook_verify_status=False,
    )


def _seed_user(db: Session, tg_id: int = 12345, username: str = "player1") -> User:
    u = User(
        telegram_user_id=tg_id,
        username=username,
        first_name="John",
        last_name="Doe",
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    db.add(u)
    db.flush()
    return u


def _seed_giveaway(db: Session) -> Giveaway:
    cat = Category(slug=f"cat-{uuid.uuid4().hex[:6]}", name="Subscription")
    prov = Provider(slug="insightx", name="InsightX", is_active=True)
    db.add_all([cat, prov])
    db.flush()
    prod = Product(
        name="Discord Nitro",
        supplier_product_id=f"sp-{uuid.uuid4().hex[:6]}",
        provider_id=prov.id,
        category_id=cat.id,
        supplier_cost=Decimal("5.00"),
        customer_price=Decimal("10.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        delivery_type="digital",
    )
    db.add(prod)
    db.flush()
    gw = Giveaway(
        name="Free Gemini Pro",
        product_id=prod.id,
        ticket_count=100,
        winner_count=1,
        starts_at=datetime.now(UTC) - timedelta(hours=1),
        ends_at=datetime.now(UTC) + timedelta(days=2),
        status="ACTIVE",
    )
    db.add(gw)
    db.flush()
    return gw


def _seed_luck_event(db: Session) -> LuckEvent:
    event = LuckEvent(
        name="Spin Arena",
        description="Daily spin",
        ticket_cost=1,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=1000,
        budget_cap=Decimal("500.00"),
        max_winners=10,
        status="ACTIVE",
        starts_at=datetime.now(UTC) - timedelta(hours=1),
        ends_at=datetime.now(UTC) + timedelta(days=1),
    )
    db.add(event)
    db.flush()
    return event


def _run(coro):
    return asyncio.run(coro)


# ===========================================================================
# 1. Giveaway Attempt Notification Delivery & Auto Topic Creation Tests
# ===========================================================================

def test_giveaway_attempt_auto_creates_topic_and_delivers_to_thread(db):
    settings = _settings()
    user = _seed_user(db, tg_id=6290000715, username="irl_NEO")
    gw = _seed_giveaway(db)

    # Initial settings: topic_thread_id is None
    svc = GiveawayAttemptNotificationSettingsService(db)
    init_cfg = svc.get_settings()
    assert init_cfg.topic_thread_id is None
    assert init_cfg.topic_name == "🎟 Giveaway Attempts"

    # Enqueue a LOSS attempt
    attempt = GiveawayAttempt(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_number=20,
        result="LOSS",
        attempted_at=datetime.now(UTC),
    )
    db.add(attempt)
    db.flush()

    enqueue_giveaway_attempt_notification(
        db,
        attempt=attempt,
        user=user,
        giveaway=gw,
        result="LOSS",
        settings=settings,
    )
    db.commit()

    # Verify delivery row is PENDING
    delivery = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_type == GIVEAWAY_TICKET_ATTEMPT
        )
    )
    assert delivery is not None
    assert delivery.status == "PENDING"
    assert delivery.channel == GIVEAWAY_ATTEMPT_NOTIFICATION_CHANNEL

    # Mock support client
    client = MagicMock()
    client.create_forum_topic.return_value = {"message_thread_id": 9988}
    client.send_message.return_value = {"message_id": 501}

    # Run worker
    delivered = _run(deliver_pending_giveaway_attempt_notifications(db, client, settings))
    assert delivered == 1

    # 1. Verify create_forum_topic was called with the correct topic name and icon color
    client.create_forum_topic.assert_called_once_with(
        chat_id=settings.effective_support_group_chat_id(),
        name="🎟 Giveaway Attempts",
        icon_color=0x6FB9F0,
    )

    # 2. Verify topic_thread_id is now saved in DB settings
    updated_cfg = svc.get_settings()
    assert updated_cfg.topic_thread_id == 9988

    # 3. Verify send_message was delivered to message_thread_id=9988 (NOT None/General!)
    client.send_message.assert_called_once()
    call_kwargs = client.send_message.call_args[1]
    assert call_kwargs["message_thread_id"] == 9988
    assert "Ticket #20 → LOSS ❌" in call_kwargs["text"]
    assert "@irl_NEO" in call_kwargs["text"]

    # 4. Verify delivery row updated
    db.refresh(delivery)
    assert delivery.status == "SENT"
    assert delivery.message_thread_id == 9988
    assert delivery.telegram_message_id == 501


def test_giveaway_attempt_reuses_existing_topic(db):
    settings = _settings()
    user = _seed_user(db, tg_id=6290000715, username="irl_NEO")
    gw = _seed_giveaway(db)

    # Pre-configure topic_thread_id = 9988
    svc = GiveawayAttemptNotificationSettingsService(db)
    svc.update_settings(topic_thread_id=9988)

    attempt = GiveawayAttempt(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_number=21,
        result="WIN",
        attempted_at=datetime.now(UTC),
    )
    db.add(attempt)
    db.flush()

    enqueue_giveaway_attempt_notification(
        db,
        attempt=attempt,
        user=user,
        giveaway=gw,
        result="WIN",
        settings=settings,
    )
    db.commit()

    client = MagicMock()
    client.send_message.return_value = {"message_id": 502}

    delivered = _run(deliver_pending_giveaway_attempt_notifications(db, client, settings))
    assert delivered == 1

    # Should NOT call create_forum_topic again
    client.create_forum_topic.assert_not_called()

    # Sent to pre-existing topic thread
    call_kwargs = client.send_message.call_args[1]
    assert call_kwargs["message_thread_id"] == 9988
    assert "WIN 🏆" in call_kwargs["text"]


def test_giveaway_attempt_thread_error_fallback_self_heals(db):
    settings = _settings()
    user = _seed_user(db, tg_id=6290000715, username="irl_NEO")
    gw = _seed_giveaway(db)

    # Pre-configure topic_thread_id = 9988 (which has been deleted in Telegram)
    svc = GiveawayAttemptNotificationSettingsService(db)
    svc.update_settings(topic_thread_id=9988)

    attempt = GiveawayAttempt(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_number=22,
        result="LOSS",
        attempted_at=datetime.now(UTC),
    )
    db.add(attempt)
    db.flush()

    enqueue_giveaway_attempt_notification(
        db,
        attempt=attempt,
        user=user,
        giveaway=gw,
        result="LOSS",
        settings=settings,
    )
    db.commit()

    client = MagicMock()
    # First call with thread_id fails with "message thread not found", second call without thread succeeds
    client.send_message.side_effect = [
        SupportApiError("Telegram API rejected sendMessage: http=400 code=400 desc='message thread not found'"),
        {"message_id": 503},
    ]

    delivered = _run(deliver_pending_giveaway_attempt_notifications(db, client, settings))
    assert delivered == 1

    # Sent message twice: first with 9988, then fallback with None
    assert client.send_message.call_count == 2
    assert client.send_message.call_args_list[0][1]["message_thread_id"] == 9988
    assert client.send_message.call_args_list[1][1]["message_thread_id"] is None

    # Stored topic_thread_id cleared to self-heal
    cfg = svc.get_settings()
    assert cfg.topic_thread_id is None


# ===========================================================================
# 2. Luck Attempt Notification Delivery & Auto Topic Creation Tests
# ===========================================================================

def test_luck_attempt_auto_creates_topic_and_delivers_to_thread(db):
    settings = _settings()
    user = _seed_user(db, tg_id=112233, username="lucky_player")
    event = _seed_luck_event(db)

    svc = LuckAttemptNotificationSettingsService(db)
    init_cfg = svc.get_settings()
    assert init_cfg.topic_thread_id is None
    assert init_cfg.topic_name == "🎲 Luck Event Attempts"

    attempt = MagicMock(
        event_id=event.id,
        tickets_burned=1,
        is_win=True,
        prize_credited=Decimal("50.00"),
        currency="EGP",
        attempt_id=str(uuid.uuid4()),
        event=event,
    )

    enqueue_luck_attempt_notification(db, attempt, user, settings)
    db.commit()

    delivery = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_type == NOTIFICATION_TYPE_LUCK_ATTEMPT
        )
    )
    assert delivery is not None
    assert delivery.status == "PENDING"
    assert delivery.channel == LUCK_ATTEMPT_NOTIFICATION_CHANNEL

    client = MagicMock()
    client.create_forum_topic.return_value = {"message_thread_id": 7766}
    client.send_message.return_value = {"message_id": 601}

    delivered = _run(deliver_pending_luck_attempt_notifications(db, client, settings))
    assert delivered == 1

    # 1. Verify create_forum_topic was called with the correct topic name and icon color
    client.create_forum_topic.assert_called_once_with(
        chat_id=settings.effective_support_group_chat_id(),
        name="🎲 Luck Event Attempts",
        icon_color=0xCB86DB,
    )

    # 2. Verify topic_thread_id is now saved in DB settings
    updated_cfg = svc.get_settings()
    assert updated_cfg.topic_thread_id == 7766

    # 3. Verify send_message was delivered to message_thread_id=7766
    client.send_message.assert_called_once()
    call_args = client.send_message.call_args
    # signature: send_message(chat_id, text, parse_mode, message_thread_id)
    assert call_args[1]["message_thread_id"] == 7766
    assert "WIN 🏆" in call_args[0][1]
    assert "@lucky_player" in call_args[0][1]

    # 4. Verify delivery row updated
    db.refresh(delivery)
    assert delivery.status == "SENT"
    assert delivery.message_thread_id == 7766
    assert delivery.telegram_message_id == 601


def test_luck_attempt_thread_error_fallback_self_heals(db):
    settings = _settings()
    user = _seed_user(db, tg_id=112233, username="lucky_player")
    event = _seed_luck_event(db)

    svc = LuckAttemptNotificationSettingsService(db)
    svc.update_settings(topic_thread_id=7766)

    attempt = MagicMock(
        event_id=event.id,
        tickets_burned=1,
        is_win=False,
        prize_credited=None,
        currency="EGP",
        attempt_id=str(uuid.uuid4()),
        event=event,
    )

    enqueue_luck_attempt_notification(db, attempt, user, settings)
    db.commit()

    client = MagicMock()
    client.send_message.side_effect = [
        SupportApiError("Telegram API rejected sendMessage: http=400 code=400 desc='message thread not found'"),
        {"message_id": 602},
    ]

    delivered = _run(deliver_pending_luck_attempt_notifications(db, client, settings))
    assert delivered == 1

    assert client.send_message.call_count == 2
    assert client.send_message.call_args_list[0][1]["message_thread_id"] == 7766
    assert client.send_message.call_args_list[1][1]["message_thread_id"] is None

    cfg = svc.get_settings()
    assert cfg.topic_thread_id is None
