"""Unit and regression tests for Customer Bot Blocked detection and Direct Messaging."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.main import app
from app.models import AdminAuditLog, AdminUser, User
from app.telegram import TelegramApiError, TelegramBot


class MockTelegramClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.sent_messages: list[dict[str, Any]] = []
        self.blocked_users: set[int] = set()

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict[str, Any]:
        if telegram_user_id in self.blocked_users:
            raise TelegramApiError(f"Telegram API rejected sendMessage: http=403 code=403 desc='Forbidden: bot was blocked by the user'")
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat": {"id": telegram_user_id},
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg


from sqlalchemy.pool import StaticPool


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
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


def test_my_chat_member_block_and_unblock(settings, db_session):
    client = MockTelegramClient(settings)
    bot = TelegramBot(settings, client, db_factory=lambda: db_session)

    # 1. Create user
    user = User(telegram_user_id=777, username="tester", is_bot_blocked=False)
    db_session.add(user)
    db_session.commit()

    # 2. Receive kicked update (user blocked bot)
    kick_update = {
        "update_id": 100,
        "my_chat_member": {
            "chat": {"id": 777, "type": "private"},
            "from": {"id": 777},
            "old_chat_member": {"status": "member"},
            "new_chat_member": {"status": "kicked"},
        },
    }
    bot.handle_update(kick_update)

    db_session.refresh(user)
    assert user.is_bot_blocked is True
    assert user.blocked_at is not None

    # 3. Receive member update (user unblocked bot)
    unblock_update = {
        "update_id": 101,
        "my_chat_member": {
            "chat": {"id": 777, "type": "private"},
            "from": {"id": 777},
            "old_chat_member": {"status": "kicked"},
            "new_chat_member": {"status": "member"},
        },
    }
    bot.handle_update(unblock_update)

    db_session.refresh(user)
    assert user.is_bot_blocked is False
    assert user.blocked_at is None


def test_user_interaction_auto_unblocks(settings, db_session):
    client = MockTelegramClient(settings)
    bot = TelegramBot(settings, client, db_factory=lambda: db_session)

    # User starts blocked
    user = User(telegram_user_id=888, username="blocked_user", is_bot_blocked=True, blocked_at=datetime.now(UTC))
    db_session.add(user)
    db_session.commit()

    # User sends a /start message
    msg_update = {
        "update_id": 200,
        "message": {
            "message_id": 50,
            "from": {"id": 888, "username": "blocked_user"},
            "chat": {"id": 888, "type": "private"},
            "text": "/start",
        },
    }
    bot.handle_update(msg_update)

    db_session.refresh(user)
    assert user.is_bot_blocked is False
    assert user.blocked_at is None


def test_customer_list_and_direct_message_api(settings, db_session):
    from app.admin_dependencies import get_current_admin
    from app.db import get_db

    admin = AdminUser(
        id=1,
        username="superadmin",
        password_hash="fake",
        role="superadmin",
        is_active=True,
    )
    u1 = User(telegram_user_id=1001, username="active_one", is_bot_blocked=False)
    u2 = User(telegram_user_id=1002, username="blocked_one", is_bot_blocked=True, blocked_at=datetime.now(UTC))
    db_session.add_all([admin, u1, u2])
    db_session.commit()

    test_client = TestClient(app)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_admin] = lambda: admin

    try:
        # Test list all
        resp = test_client.get("/api/v1/admin/customers")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        items = {item["telegram_user_id"]: item for item in data["items"]}
        assert items[1001]["is_bot_blocked"] is False
        assert items[1002]["is_bot_blocked"] is True

        # Test filter is_blocked=true
        resp_blocked = test_client.get("/api/v1/admin/customers?is_blocked=true")
        assert resp_blocked.status_code == 200
        assert resp_blocked.json()["total"] == 1
        assert resp_blocked.json()["items"][0]["telegram_user_id"] == 1002

        # Test filter is_blocked=false
        resp_active = test_client.get("/api/v1/admin/customers?is_blocked=false")
        assert resp_active.status_code == 200
        assert resp_active.json()["total"] == 1
        assert resp_active.json()["items"][0]["telegram_user_id"] == 1001

        # Test send direct message to active customer
        with patch("app.admin.customers.TelegramClient") as MockTG:
            mock_inst = MagicMock()
            MockTG.return_value = mock_inst
            msg_resp = test_client.post(
                f"/api/v1/admin/customers/{u1.id}/message",
                json={"message": "Hello from Subzone support!"},
            )
            assert msg_resp.status_code == 200
            mock_inst.send_message.assert_called_once_with(1001, "Hello from Subzone support!")

        # Test send direct message to blocked customer -> returns 400
        blocked_resp = test_client.post(
            f"/api/v1/admin/customers/{u2.id}/message",
            json={"message": "Trying to message blocked user"},
        )
        assert blocked_resp.status_code == 400
        assert "Customer has blocked the bot" in blocked_resp.json()["detail"]

        # Test send direct message that encounters 403 on the fly
        u3 = User(telegram_user_id=1003, username="stealth_blocked", is_bot_blocked=False)
        db_session.add(u3)
        db_session.commit()

        with patch("app.admin.customers.TelegramClient") as MockTG:
            mock_inst = MagicMock()
            mock_inst.send_message.side_effect = TelegramApiError("http=403 code=403 desc='Forbidden: bot was blocked by the user'")
            MockTG.return_value = mock_inst
            fail_resp = test_client.post(
                f"/api/v1/admin/customers/{u3.id}/message",
                json={"message": "Testing real-time block detection on send"},
            )
            assert fail_resp.status_code == 400
            assert "Status updated to Blocked" in fail_resp.json()["detail"]

        db_session.refresh(u3)
        assert u3.is_bot_blocked is True
        assert u3.blocked_at is not None

    finally:
        app.dependency_overrides.clear()
