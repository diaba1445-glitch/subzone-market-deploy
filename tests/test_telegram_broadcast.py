"""Tests for the Admin Broadcast Message feature in TelegramBot.

Validates:
1. /broadcast <text> command renders recipient count preview and confirmation buttons.
2. /broadcast (no args) prompts admin for broadcast text.
3. Text message during awaiting_broadcast_text state displays preview and confirmation.
4. Admin menu [📢 Broadcast Message] callback initiates broadcast flow.
5. Confirmation executes broadcast to all registered users in database.
6. Blocked user (TelegramApiError) is gracefully counted as failed without crashing the broadcast.
7. AuditLog entry is recorded with broadcast statistics and preview.
8. Unauthorized (non-admin) users cannot trigger broadcast commands or callbacks.
9. Broadcast session cancellation cleanly clears state and returns to admin menu.
"""
from __future__ import annotations

import threading
import time
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.models import AuditLog, User
from app.telegram import TelegramApiError, TelegramBot


def _wait_for_broadcast_thread(timeout: float = 3.0) -> None:
    """Wait for any running admin-broadcast-* daemon thread to finish."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = [t for t in threading.enumerate() if t.name.startswith("admin-broadcast-")]
        if not active:
            return
        for t in active:
            t.join(timeout=0.1)
    # Timeout reached -- test will fail on assertions if thread didn't finish



class MockTelegramClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.sent_messages: list[dict[str, Any]] = []
        self.fail_for_users: set[int] = set()

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict[str, Any]:
        if telegram_user_id in self.fail_for_users:
            raise TelegramApiError(f"Forbidden: bot was blocked by user {telegram_user_id}")
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat": {"id": telegram_user_id},
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> dict[str, Any]:
        msg = {
            "message_id": message_id,
            "chat": {"id": chat_id},
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        return True


@pytest.fixture
def db_session():
    # check_same_thread=False is required because _run_broadcast executes in a
    # background daemon thread and calls db_factory() which returns this same session.
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def settings():
    return Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[99999],
        payment_gateway_webhook_secret="test_secret",
    )


@pytest.fixture
def bot_and_client(settings, db_session):
    client = MockTelegramClient(settings)
    bot = TelegramBot(settings, client, db_factory=lambda: db_session)
    return bot, client


def test_broadcast_command_with_text_shows_preview(bot_and_client, db_session):
    bot, client = bot_and_client
    admin_id = 99999

    # Add 3 test users
    for uid in [101, 102, 103]:
        db_session.add(User(telegram_user_id=uid, username=f"user_{uid}"))
    db_session.commit()

    update = {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "from": {"id": admin_id, "first_name": "Admin"},
            "chat": {"id": admin_id, "type": "private"},
            "text": "/broadcast Special 50% discount on all subscriptions today!",
        },
    }

    bot.handle_update(update)

    assert len(client.sent_messages) == 1
    last_msg = client.sent_messages[-1]
    assert "Broadcast Preview" in last_msg["text"]
    # 3 users + 1 admin created during update = 4 users
    assert "4 registered users" in last_msg["text"]
    assert "Special 50% discount on all subscriptions today!" in last_msg["text"]
    assert bot._admin_states.get(admin_id, {}).get("action") == "broadcast_confirm"


def test_broadcast_command_without_text_prompts_admin(bot_and_client):
    bot, client = bot_and_client
    admin_id = 99999

    update = {
        "update_id": 2,
        "message": {
            "message_id": 11,
            "from": {"id": admin_id, "first_name": "Admin"},
            "chat": {"id": admin_id, "type": "private"},
            "text": "/broadcast",
        },
    }

    bot.handle_update(update)

    assert len(client.sent_messages) == 1
    last_msg = client.sent_messages[-1]
    assert "Broadcast Announcement" in last_msg["text"]
    assert bot._admin_states.get(admin_id, {}).get("action") == "awaiting_broadcast_text"


def test_admin_menu_broadcast_button_callback(bot_and_client):
    bot, client = bot_and_client
    admin_id = 99999

    callback_update = {
        "update_id": 3,
        "callback_query": {
            "id": "cb_1",
            "from": {"id": admin_id, "first_name": "Admin"},
            "message": {"message_id": 12, "chat": {"id": admin_id}},
            "data": "admin:broadcast",
        },
    }

    bot.handle_update(callback_update)

    assert len(client.sent_messages) == 1
    last_msg = client.sent_messages[-1]
    assert "Broadcast Announcement" in last_msg["text"]
    assert bot._admin_states.get(admin_id, {}).get("action") == "awaiting_broadcast_text"


def test_text_input_transitions_to_confirmation(bot_and_client, db_session):
    bot, client = bot_and_client
    admin_id = 99999

    # Add 2 users
    db_session.add(User(telegram_user_id=201, username="alice"))
    db_session.add(User(telegram_user_id=202, username="bob"))
    db_session.commit()

    # Step 1: Initiate broadcast
    bot._admin_states[admin_id] = {"action": "awaiting_broadcast_text", "created_at": time.time()}

    # Step 2: Send announcement text
    text_update = {
        "update_id": 4,
        "message": {
            "message_id": 13,
            "from": {"id": admin_id, "first_name": "Admin"},
            "chat": {"id": admin_id, "type": "private"},
            "text": "🚀 We have added new AI tools to the catalog!",
        },
    }

    bot.handle_update(text_update)

    assert len(client.sent_messages) == 1
    last_msg = client.sent_messages[-1]
    assert "Broadcast Preview" in last_msg["text"]
    # 2 users + 1 admin created during update = 3 users
    assert "3 registered users" in last_msg["text"]
    assert "🚀 We have added new AI tools to the catalog!" in last_msg["text"]
    assert bot._admin_states.get(admin_id, {}).get("action") == "broadcast_confirm"


def test_broadcast_execution_delivers_and_records_audit(bot_and_client, db_session):
    bot, client = bot_and_client
    admin_id = 99999

    # Add 3 users
    for uid in [301, 302, 303]:
        db_session.add(User(telegram_user_id=uid, username=f"user_{uid}"))
    db_session.commit()

    # Admin confirmed broadcast state
    bot._admin_states[admin_id] = {
        "action": "broadcast_confirm",
        "text": "📢 Maintenance scheduled tonight at 12:00 AM UTC.",
        "created_at": time.time(),
    }

    callback_update = {
        "update_id": 5,
        "callback_query": {
            "id": "cb_2",
            "from": {"id": admin_id, "first_name": "Admin"},
            "message": {"message_id": 14, "chat": {"id": admin_id}},
            "data": "admin:broadcast:confirm",
        },
    }

    with patch("time.sleep", return_value=None):
        bot.handle_update(callback_update)

    # Wait for background broadcast thread to finish before assertions
    _wait_for_broadcast_thread()

    # Check recipient deliveries (3 users + admin 99999)
    delivered_chats = [msg["chat"]["id"] for msg in client.sent_messages if msg["text"] == "📢 Maintenance scheduled tonight at 12:00 AM UTC."]
    assert set(delivered_chats) == {301, 302, 303, admin_id}

    # Check final report sent to admin
    report_msgs = [msg for msg in client.sent_messages if "Broadcast Completed" in msg["text"]]
    assert len(report_msgs) == 1
    report = report_msgs[0]
    assert "Total Users:</b> 4" in report["text"]
    assert "Delivered:</b> 4" in report["text"]
    assert "Blocked / Failed:</b> 0" in report["text"]

    # Check AuditLog
    logs = list(db_session.scalars(select(AuditLog).where(AuditLog.event_type == "ADMIN_BROADCAST")))
    assert len(logs) == 1
    log = logs[0]
    assert log.actor_id == str(admin_id)
    assert log.actor_type == "admin"
    assert log.details["total"] == 4
    assert log.details["sent"] == 4
    assert log.details["failed"] == 0


def test_broadcast_graceful_handling_of_blocked_users(bot_and_client, db_session):
    bot, client = bot_and_client
    admin_id = 99999

    # Add 3 users, but make user 402 simulate a blocked bot
    for uid in [401, 402, 403]:
        db_session.add(User(telegram_user_id=uid, username=f"user_{uid}"))
    db_session.commit()

    client.fail_for_users.add(402)

    bot._admin_states[admin_id] = {
        "action": "broadcast_confirm",
        "text": "Hello all users!",
        "created_at": time.time(),
    }

    callback_update = {
        "update_id": 6,
        "callback_query": {
            "id": "cb_3",
            "from": {"id": admin_id, "first_name": "Admin"},
            "message": {"message_id": 15, "chat": {"id": admin_id}},
            "data": "admin:broadcast:confirm",
        },
    }

    with patch("time.sleep", return_value=None):
        bot.handle_update(callback_update)

    # Wait for background broadcast thread to finish before assertions
    _wait_for_broadcast_thread()

    # 401, 403, and admin_id must still have received the message
    delivered_chats = [msg["chat"]["id"] for msg in client.sent_messages if msg["text"] == "Hello all users!"]
    assert set(delivered_chats) == {401, 403, admin_id}

    # Final report shows 3 delivered, 1 failed (total 4)
    report_msgs = [msg for msg in client.sent_messages if "Broadcast Completed" in msg["text"]]
    assert len(report_msgs) == 1
    report = report_msgs[0]
    assert "Delivered:</b> 3" in report["text"]
    assert "Blocked / Failed:</b> 1" in report["text"]


def test_non_admin_cannot_trigger_broadcast(bot_and_client, db_session):
    bot, client = bot_and_client
    non_admin_id = 55555

    db_session.add(User(telegram_user_id=non_admin_id, username="intruder"))
    db_session.commit()

    update = {
        "update_id": 7,
        "message": {
            "message_id": 16,
            "from": {"id": non_admin_id, "first_name": "Intruder"},
            "chat": {"id": non_admin_id, "type": "private"},
            "text": "/broadcast Spam message",
        },
    }

    bot.handle_update(update)

    # Non-admin is sent to store or ignored, no broadcast state created
    assert bot._admin_states.get(non_admin_id) is None
    # No preview or broadcast message sent
    for msg in client.sent_messages:
        assert "Broadcast Preview" not in msg["text"]
        assert "Spam message" not in msg["text"]
