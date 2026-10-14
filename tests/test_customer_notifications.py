"""tests/test_customer_notifications.py

Comprehensive test suite for New Customer Notifications and Forum Topic routing.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    CustomerNotificationSettings,
    NotificationDelivery,
    User,
)
from app.services.customer_notifications import (
    CUSTOMER_NOTIFICATION_CHANNEL,
    NOTIFICATION_TYPE_NEW_CUSTOMER,
    CustomerNotificationSettingsService,
    deliver_pending_customer_notifications,
    enqueue_new_customer_notification,
    format_new_customer_notification,
)
from app.services.orders import OrderService


# ===========================================================================
# Fixtures
# ===========================================================================

@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def db(engine):
    SessionTest = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SessionTest()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def settings():
    return Settings(
        app_env="test",
        database_url="sqlite://",
        telegram_bot_token="test_token",
        support_bot_token="test_support_token",
        support_chat_id=-1001234567890,
        support_group_chat_id=-1001234567890,
        support_general_thread_id=100,
    )


class MockSupportClient:
    def __init__(self, topic_id: int = 555) -> None:
        self.topic_id = topic_id
        self.sent_messages: list[dict[str, Any]] = []
        self.created_topics: list[dict[str, Any]] = []
        self.fail_send = False
        self.fail_topic = False

    def create_forum_topic(
        self, chat_id: int, name: str, icon_color: int | None = None
    ) -> dict[str, Any]:
        if self.fail_topic:
            raise RuntimeError("Failed to create topic")
        result = {"message_thread_id": self.topic_id, "name": name}
        self.created_topics.append({"chat_id": chat_id, "name": name, "result": result})
        return result

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: int | None = None,
        parse_mode: str | None = None,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        if self.fail_send:
            raise RuntimeError("Telegram sendMessage failed")
        msg = {
            "message_id": 99900 + len(self.sent_messages),
            "chat_id": chat_id,
            "text": text,
            "message_thread_id": message_thread_id,
        }
        self.sent_messages.append(msg)
        return msg


# ===========================================================================
# Settings Service Tests
# ===========================================================================

def test_customer_notification_settings_initialization(db: Session):
    svc = CustomerNotificationSettingsService(db)
    s = svc.get_settings()
    assert s.id == 1
    assert s.new_customer_enabled is True
    assert s.topic_thread_id is None
    assert s.topic_name == "👤 New Customers"


def test_customer_notification_settings_update(db: Session):
    svc = CustomerNotificationSettingsService(db)
    updated = svc.update_settings(
        new_customer_enabled=False,
        topic_thread_id=777,
        topic_name="👥 Customers Alert",
        updated_by="admin_test",
    )
    assert updated.new_customer_enabled is False
    assert updated.topic_thread_id == 777
    assert updated.topic_name == "👥 Customers Alert"
    assert updated.updated_by == "admin_test"

    # Reload from DB
    reloaded = svc.get_settings()
    assert reloaded.new_customer_enabled is False
    assert reloaded.topic_thread_id == 777


def test_sync_or_create_topic(db: Session):
    svc = CustomerNotificationSettingsService(db)
    mock_client = MockSupportClient(topic_id=4321)

    thread_id = svc.sync_or_create_topic(mock_client, chat_id=-1001234567890)
    assert thread_id == 4321
    assert len(mock_client.created_topics) == 1

    s = svc.get_settings()
    assert s.topic_thread_id == 4321

    # Calling again should reuse existing topic
    thread_id2 = svc.sync_or_create_topic(mock_client, chat_id=-1001234567890)
    assert thread_id2 == 4321
    assert len(mock_client.created_topics) == 1  # No second create call


# ===========================================================================
# Enqueue Tests
# ===========================================================================

def test_enqueue_new_customer_notification(db: Session, settings: Settings):
    now = datetime.now(UTC)
    user = User(
        telegram_user_id=12345678,
        username="newuser",
        first_name="Jane",
        last_name="Doe",
        language_code="en",
        registered_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.commit()

    delivery = enqueue_new_customer_notification(db, user, settings)
    assert delivery is not None
    assert delivery.notification_type == NOTIFICATION_TYPE_NEW_CUSTOMER
    assert delivery.channel == CUSTOMER_NOTIFICATION_CHANNEL
    assert delivery.status == "PENDING"
    assert delivery.idempotency_key == "new_customer:12345678"
    assert delivery.payload["username"] == "newuser"
    assert delivery.payload["total_customers"] == 1

    # Duplicate enqueue for same customer must be skipped
    dup = enqueue_new_customer_notification(db, user, settings)
    assert dup is None


def test_enqueue_skipped_when_disabled(db: Session, settings: Settings):
    svc = CustomerNotificationSettingsService(db)
    svc.update_settings(new_customer_enabled=False)

    now = datetime.now(UTC)
    user = User(
        telegram_user_id=98765432,
        username="disabled_test",
        registered_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.commit()

    delivery = enqueue_new_customer_notification(db, user, settings)
    assert delivery is None

    # Verify no delivery was queued
    deliveries = list(db.scalars(select(NotificationDelivery)))
    assert len(deliveries) == 0


def test_upsert_user_enqueues_notification(db: Session, settings: Settings):
    order_svc = OrderService(db, settings)
    user = order_svc.upsert_user(
        telegram_user_id=88889999,
        username="buyer_one",
        first_name="Buyer",
        last_name="One",
        language_code="ar",
    )
    assert user.id is not None

    deliveries = list(
        db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == "new_customer:88889999"
            )
        )
    )
    assert len(deliveries) == 1
    assert deliveries[0].status == "PENDING"

    # Subsequent upsert_user for existing user does not enqueue another
    order_svc.upsert_user(
        telegram_user_id=88889999,
        username="buyer_one_updated",
        first_name="Buyer",
        last_name="One",
        language_code="ar",
    )
    deliveries2 = list(
        db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == "new_customer:88889999"
            )
        )
    )
    assert len(deliveries2) == 1


# ===========================================================================
# Delivery Worker Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_deliver_pending_customer_notifications(db: Session, settings: Settings):
    mock_client = MockSupportClient(topic_id=1234)

    now = datetime.now(UTC)
    user = User(
        telegram_user_id=55554444,
        username="fresh_user",
        first_name="Fresh",
        last_name="Customer",
        language_code="en",
        registered_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.commit()

    enqueue_new_customer_notification(db, user, settings)
    db.commit()

    delivered = await deliver_pending_customer_notifications(db, mock_client, settings)
    assert delivered == 1
    assert len(mock_client.sent_messages) == 1

    sent_msg = mock_client.sent_messages[0]
    assert sent_msg["message_thread_id"] == 1234
    assert "Fresh Customer" in sent_msg["text"]
    assert "@fresh_user" in sent_msg["text"]
    assert "55554444" in sent_msg["text"]
    assert "Total Customers:</b> 1" in sent_msg["text"]

    # Delivery row updated to SENT
    deliv = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == "new_customer:55554444"
        )
    )
    assert deliv.status == "SENT"
    assert deliv.telegram_message_id is not None
    assert deliv.message_thread_id == 1234


@pytest.mark.asyncio
async def test_delivery_failure_increments_attempts(db: Session, settings: Settings):
    mock_client = MockSupportClient(topic_id=1234)
    mock_client.fail_send = True

    now = datetime.now(UTC)
    user = User(
        telegram_user_id=77776666,
        username="fail_user",
        registered_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.commit()

    enqueue_new_customer_notification(db, user, settings)
    db.commit()

    delivered = await deliver_pending_customer_notifications(db, mock_client, settings)
    assert delivered == 0

    deliv = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == "new_customer:77776666"
        )
    )
    assert deliv.status == "FAILED"
    assert deliv.attempts == 1
    assert "Telegram sendMessage failed" in deliv.last_error


# ===========================================================================
# Telegram Bot Callback Tests
# ===========================================================================

def test_telegram_bot_customer_notifications_menu_and_toggle(db: Session, settings: Settings):
    from app.telegram import TelegramBot

    mock_client = MockSupportClient(topic_id=1234)
    bot = TelegramBot(settings, client=mock_client, db_factory=lambda: db)

    # 1. Render menu
    bot._render_customer_notifications_menu(chat_id=999, db=db)
    assert len(mock_client.sent_messages) == 1
    menu_msg = mock_client.sent_messages[0]
    assert "New Customer Notifications" in menu_msg["text"]
    assert "🟢 Enabled" in menu_msg["text"]

    # 2. Toggle to disabled
    bot._toggle_customer_notifications(chat_id=999, db=db, admin_uid=888)
    svc = CustomerNotificationSettingsService(db)
    assert svc.get_settings().new_customer_enabled is False

    # 3. Toggle back to enabled
    bot._toggle_customer_notifications(chat_id=999, db=db, admin_uid=888)
    assert svc.get_settings().new_customer_enabled is True


# ===========================================================================
# Admin API Tests
# ===========================================================================

def test_admin_api_customer_notifications_endpoints(db: Session, settings: Settings):
    from fastapi.testclient import TestClient
    from app.admin_dependencies import get_current_admin
    from app.db import get_db
    from app.main import app
    from app.models import AdminUser

    admin = AdminUser(
        id=1,
        username="superadmin",
        password_hash="test",
        is_active=True,
        role="superadmin",
    )

    def _override_db():
        yield db

    def _override_admin():
        return admin

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_admin] = _override_admin

    try:
        client = TestClient(app, base_url="http://localhost:8000")

        # 1. GET settings
        res = client.get("/api/v1/admin/customers/notifications/settings")
        assert res.status_code == 200
        data = res.json()
        assert data["new_customer_enabled"] is True
        assert data["topic_name"] == "👤 New Customers"

        # 2. PATCH settings
        patch_res = client.patch(
            "/api/v1/admin/customers/notifications/settings",
            json={"new_customer_enabled": False, "topic_name": "👥 New VIPs"},
        )
        assert patch_res.status_code == 200
        patch_data = patch_res.json()
        assert patch_data["new_customer_enabled"] is False
        assert patch_data["topic_name"] == "👥 New VIPs"

        # 3. Verify in DB
        svc = CustomerNotificationSettingsService(db)
        assert svc.get_settings().new_customer_enabled is False
        assert svc.get_settings().topic_name == "👥 New VIPs"
    finally:
        app.dependency_overrides.clear()


def test_admin_api_non_admin_forbidden(db: Session):
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app, base_url="http://localhost:8000")
    # Request without admin credentials / session
    res = client.get("/api/v1/admin/customers/notifications/settings")
    assert res.status_code in (401, 403)


# ===========================================================================
# Edge Case & Safety Tests
# ===========================================================================

def test_format_new_customer_notification_long_inputs_and_html_special_chars():
    payload = {
        "first_name": "<script>alert('xss')</script> " + "A" * 300,
        "last_name": "<b>BoldLastName</b> & More",
        "username": "super_long_user_name_with_special_<chars>&" + "Z" * 100,
        "telegram_user_id": 999111,
        "language_code": "ar_EG_CUSTOM",
        "registered_at": "2026-09-20T22:30:00+00:00",
    }
    formatted = format_new_customer_notification(payload)

    # HTML special characters must be escaped
    assert "<script>" not in formatted
    assert "&lt;script&gt;" in formatted
    assert "<b>BoldLastName</b>" not in formatted
    assert "&lt;b&gt;BoldLastName&lt;/b&gt;" in formatted
    assert "&amp;" in formatted

    # Length must be safely capped and reasonable
    assert len(formatted) < 1000


@pytest.mark.asyncio
async def test_deliver_pending_topic_deleted_self_healing_fallback(db: Session, settings: Settings):
    from datetime import timedelta

    class MockDeletedTopicClient:
        def __init__(self):
            self.sent_messages = []

        def send_message(self, chat_id, text, parse_mode=None, message_thread_id=None):
            if message_thread_id == 888:
                # Simulate Telegram rejecting due to deleted forum topic
                raise RuntimeError("Bad Request: message thread not found")
            msg = {"message_id": 77711, "chat_id": chat_id, "message_thread_id": message_thread_id}
            self.sent_messages.append(msg)
            return msg

    mock_client = MockDeletedTopicClient()
    svc = CustomerNotificationSettingsService(db)
    svc.update_settings(topic_thread_id=888)

    now = datetime.now(UTC)
    user = User(
        telegram_user_id=444333,
        username="deleted_topic_tester",
        registered_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.commit()

    enqueue_new_customer_notification(db, user, settings)
    db.commit()

    # Deliver: should detect thread error, fallback to None thread, and clear stored thread_id to self-heal
    delivered = await deliver_pending_customer_notifications(db, mock_client, settings)
    assert delivered == 1
    assert len(mock_client.sent_messages) == 1
    # Delivered without thread_id
    assert mock_client.sent_messages[0]["message_thread_id"] is None

    # Stored topic_thread_id must be cleared to None for self-healing
    reloaded_settings = svc.get_settings()
    assert reloaded_settings.topic_thread_id is None


def test_stale_pending_cleanup_when_disabled(db: Session, settings: Settings):
    from datetime import timedelta

    svc = CustomerNotificationSettingsService(db)
    svc.update_settings(new_customer_enabled=False)

    old_time = datetime.now(UTC) - timedelta(hours=30)
    deliv = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_NEW_CUSTOMER,
        channel=CUSTOMER_NOTIFICATION_CHANNEL,
        recipient="-1001234567890",
        idempotency_key="new_customer:old_stale_1",
        payload={"username": "stale_one"},
        status="PENDING",
        created_at=old_time,
    )
    db.add(deliv)
    db.commit()

    mock_client = MockSupportClient()
    _ = asyncio.run(deliver_pending_customer_notifications(db, mock_client, settings))

    db.refresh(deliv)
    assert deliv.status == "SKIPPED"
    assert "disabled for >24h" in deliv.last_error


def test_format_new_customer_notification_total_customers():
    # Regular integer count
    p1 = {"first_name": "Alice", "total_customers": 14}
    res1 = format_new_customer_notification(p1)
    assert "<b>Total Customers:</b> 14" in res1

    # Large integer with thousands separator
    p2 = {"first_name": "Bob", "total_customers": 12500}
    res2 = format_new_customer_notification(p2)
    assert "<b>Total Customers:</b> 12,500" in res2

    # Missing total_customers -> N/A
    p3 = {"first_name": "Charlie"}
    res3 = format_new_customer_notification(p3)
    assert "<b>Total Customers:</b> N/A" in res3


@pytest.mark.asyncio
async def test_deliver_pending_legacy_payload_fallback(db: Session, settings: Settings):
    # Simulate an existing pending delivery row without total_customers in payload
    mock_client = MockSupportClient(topic_id=1234)
    now = datetime.now(UTC)

    u1 = User(telegram_user_id=111000, username="user_one", registered_at=now, last_activity_at=now)
    u2 = User(telegram_user_id=222000, username="user_two", registered_at=now, last_activity_at=now)
    db.add_all([u1, u2])
    db.commit()

    legacy_delivery = NotificationDelivery(
        notification_type=NOTIFICATION_TYPE_NEW_CUSTOMER,
        channel=CUSTOMER_NOTIFICATION_CHANNEL,
        recipient="-1001234567890",
        idempotency_key="new_customer:legacy_1",
        payload={
            "telegram_user_id": 222000,
            "username": "user_two",
            "first_name": "Two",
            # Note: total_customers is omitted here
        },
        status="PENDING",
    )
    db.add(legacy_delivery)
    db.commit()

    delivered = await deliver_pending_customer_notifications(db, mock_client, settings)
    assert delivered == 1
    assert len(mock_client.sent_messages) == 1

    msg = mock_client.sent_messages[0]
    # Fallback should count 2 users in DB
    assert "<b>Total Customers:</b> 2" in msg["text"]


def test_multiple_customers_sequential_total_customers_count(db: Session, settings: Settings):
    order_svc = OrderService(db, settings)

    u1 = order_svc.upsert_user(1001, "first", "First", "Customer", "en")
    d1 = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == "new_customer:1001"))
    assert d1 is not None
    assert d1.payload["total_customers"] == 1

    u2 = order_svc.upsert_user(1002, "second", "Second", "Customer", "en")
    d2 = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == "new_customer:1002"))
    assert d2 is not None
    assert d2.payload["total_customers"] == 2

    u3 = order_svc.upsert_user(1003, "third", "Third", "Customer", "en")
    d3 = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == "new_customer:1003"))
    assert d3 is not None
    assert d3.payload["total_customers"] == 3


@pytest.mark.asyncio
async def test_purchase_worker_does_not_claim_new_customer_notifications(db: Session, settings: Settings):
    from app.services.purchase_notifications import deliver_pending_purchase_notifications

    now = datetime.now(UTC)
    user = User(telegram_user_id=777888, username="test_new_cust", registered_at=now, last_activity_at=now)
    db.add(user)
    db.commit()

    delivery = enqueue_new_customer_notification(db, user, settings)
    db.commit()
    assert delivery is not None
    assert delivery.status == "PENDING"
    assert delivery.attempts == 0

    mock_support = MagicMock()
    # Execute purchase notification worker
    await deliver_pending_purchase_notifications(db, mock_support, settings)

    # Verification: Purchase worker MUST NOT touch or fail NEW_CUSTOMER
    db.refresh(delivery)
    assert delivery.status == "PENDING"
    assert delivery.attempts == 0
    assert delivery.last_error is None

    # Customer notification worker CAN now claim and deliver it cleanly
    mock_support.create_forum_topic.return_value = 555
    mock_support.send_message.return_value = {"message_id": 99001}
    delivered = await deliver_pending_customer_notifications(db, mock_support, settings)
    assert delivered == 1

    db.refresh(delivery)
    assert delivery.status == "SENT"
    assert delivery.attempts == 1
    assert delivery.telegram_message_id == 99001



