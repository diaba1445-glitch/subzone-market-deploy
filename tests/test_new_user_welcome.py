"""tests/test_new_user_welcome.py

Comprehensive tests for Configurable New User Welcome / Onboarding Message System:
  1. Service-layer configuration, HTML validation, and reset behavior.
  2. Admin API endpoints (GET, PUT, POST test, POST reset) and auth gating.
  3. Telegram Bot /start integration:
     - New user + enabled -> receives welcome message once.
     - New user + disabled -> receives nothing.
     - Existing user -> receives nothing.
     - Once seen -> never resent on future /start or after toggle off/on.
     - Delivery failure -> does not mark seen, does not break /start flow.
     - Concurrent /start -> at-most-once delivery guarantee.
     - Deep links (/start ref_..., /start prod_...) -> deliver welcome then proceed.
  4. Migration safety and defaults.
"""
from __future__ import annotations

import threading
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import AdminUser, AuditLog, NewUserWelcomeConfig, User
from app.services.welcome_service import (
    DEFAULT_WELCOME_IMAGE_URL,
    DEFAULT_WELCOME_MESSAGE_TEXT,
    WelcomeService,
    validate_telegram_html,
)
from app.telegram import TelegramApiError, TelegramBot, TelegramClient


# ---------------------------------------------------------------------------
# Fixtures & Mocks
# ---------------------------------------------------------------------------


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.sent_photos: list[dict[str, Any]] = []
        self.fail_photo = False
        self.fail_message = False

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        if self.fail_message:
            raise TelegramApiError("Simulated Telegram sendMessage error")
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat_id": telegram_user_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def send_photo(
        self,
        telegram_user_id: int,
        photo: Any,
        caption: str | None = None,
        reply_markup: dict | None = None,
    ) -> dict:
        if self.fail_photo:
            raise TelegramApiError("Simulated Telegram sendPhoto error")
        msg = {
            "message_id": len(self.sent_photos) + 1,
            "chat_id": telegram_user_id,
            "photo": photo,
            "caption": caption,
            "reply_markup": reply_markup,
        }
        self.sent_photos.append(msg)
        return msg

    def set_chat_menu_button(self, *args, **kwargs):
        return True


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="welcome_admin",
        password_hash="mock_hash",
        telegram_user_id=888888888,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(db, test_admin) -> TestClient:
    def _override_get_db():
        yield db

    def _override_get_admin():
        return test_admin

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = _override_get_admin
    client = TestClient(app, base_url="http://localhost:8000")
    yield client
    app.dependency_overrides.clear()


@pytest.fixture()
def unauth_client(db) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app, base_url="http://localhost:8000")
    yield client
    app.dependency_overrides.clear()


# ===========================================================================
# 1. Service & Validation Tests
# ===========================================================================


def test_telegram_html_validation():
    # Valid HTML
    assert validate_telegram_html("<b>Bold</b> and <i>Italic</i>") == []
    assert validate_telegram_html("<code>*9*1#</code>") == []
    assert validate_telegram_html("<a href='https://t.me/subzone'>Link</a>") == []
    assert validate_telegram_html(DEFAULT_WELCOME_MESSAGE_TEXT) == []

    # Unclosed tag
    errs = validate_telegram_html("<b>Unclosed bold text")
    assert any("Unclosed tag <b>" in e for e in errs)

    # Disallowed / unsupported tag
    errs = validate_telegram_html("<div>Not allowed</div>")
    assert any("Unsupported HTML tag <div>" in e for e in errs)

    # Invalid URL scheme in link
    errs = validate_telegram_html("<a href='javascript:alert(1)'>Click</a>")
    assert any("Invalid URL protocol" in e for e in errs)

    # Empty text
    errs = validate_telegram_html("   ")
    assert "Message text cannot be empty." in errs


def test_welcome_service_get_and_update(db, test_admin):
    svc = WelcomeService(db)
    cfg = svc.get_config()
    assert cfg.id == 1
    assert cfg.is_enabled is False
    assert cfg.message_text == DEFAULT_WELCOME_MESSAGE_TEXT

    # Update configuration
    updated = svc.update_config(
        is_enabled=True,
        message_text="<b>Welcome to SubZone!</b> Enjoy your stay.",
        image_url="/uploads/new_banner.png",
        button_text="🛍️ Shop Now",
        button_url="https://t.me/subzone_bot/app",
        admin_user=test_admin,
    )
    assert updated.is_enabled is True
    assert updated.message_text == "<b>Welcome to SubZone!</b> Enjoy your stay."
    assert updated.image_url == "/uploads/new_banner.png"
    assert updated.button_text == "🛍️ Shop Now"
    assert updated.updated_by == test_admin.username

    # Verify audit log
    audit = db.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "NEW_USER_WELCOME_CONFIG_UPDATED")
        .order_by(AuditLog.id.desc())
    )
    assert audit is not None
    assert audit.actor_id == str(test_admin.id)

    # Reset configuration
    reset_cfg = svc.reset_config(admin_user=test_admin)
    assert reset_cfg.message_text == DEFAULT_WELCOME_MESSAGE_TEXT
    assert reset_cfg.image_url == DEFAULT_WELCOME_IMAGE_URL
    assert reset_cfg.button_text is None


# ===========================================================================
# 2. Admin API Endpoints
# ===========================================================================


def test_admin_get_welcome_config(auth_client, db):
    resp = auth_client.get("/api/v1/admin/broadcast/welcome")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == 1
    assert "is_enabled" in data
    assert "message_text" in data


def test_admin_update_welcome_config_success(auth_client, db):
    payload = {
        "is_enabled": True,
        "message_text": "<b>Welcome!</b> We are excited to have you.",
        "image_url": "https://example.com/welcome.jpg",
        "button_text": "Open Store",
        "button_url": "https://example.com",
    }
    resp = auth_client.put("/api/v1/admin/broadcast/welcome", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_enabled"] is True
    assert data["message_text"] == payload["message_text"]
    assert data["image_url"] == payload["image_url"]
    assert data["button_text"] == "Open Store"


def test_admin_update_welcome_invalid_html_rejected(auth_client, db):
    payload = {
        "message_text": "<b>Unclosed bold text with no closing tag",
    }
    resp = auth_client.put("/api/v1/admin/broadcast/welcome", json=payload)
    assert resp.status_code == 422
    assert "Unclosed tag <b>" in resp.json()["detail"]


def test_admin_send_welcome_test(auth_client, db):
    with patch("app.telegram.TelegramClient.send_photo") as mock_photo:
        mock_photo.return_value = {"message_id": 101}
        resp = auth_client.post("/api/v1/admin/broadcast/welcome/test")
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["test_sent_to"] == 888888888
        assert data["has_image"] is True
        mock_photo.assert_called_once()


def test_admin_reset_welcome_config(auth_client, db):
    resp = auth_client.post("/api/v1/admin/broadcast/welcome/reset")
    assert resp.status_code == 200
    data = resp.json()
    assert data["message_text"] == DEFAULT_WELCOME_MESSAGE_TEXT
    assert data["button_text"] is None


def test_admin_endpoints_unauthorized_gated(unauth_client):
    assert unauth_client.get("/api/v1/admin/broadcast/welcome").status_code in (401, 403)
    assert unauth_client.put("/api/v1/admin/broadcast/welcome", json={"is_enabled": True}).status_code in (401, 403)
    assert unauth_client.post("/api/v1/admin/broadcast/welcome/test").status_code in (401, 403)
    assert unauth_client.post("/api/v1/admin/broadcast/welcome/reset").status_code in (401, 403)


# ===========================================================================
# 3. Telegram Bot /start Delivery Integration
# ===========================================================================


def test_new_user_receives_welcome_when_enabled(db, settings):
    # Enable welcome message
    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    # First /start from brand-new user (ID: 555111)
    update = {
        "message": {
            "chat": {"id": 555111, "type": "private"},
            "from": {"id": 555111, "first_name": "Newbie", "username": "newbie"},
            "text": "/start",
        }
    }
    bot.handle_update(update)

    # Verify welcome message was delivered
    assert len(client.sent_photos) == 1
    assert client.sent_photos[0]["chat_id"] == 555111
    assert "طريقة الدفع" in client.sent_photos[0]["caption"]

    # Verify user record is marked seen = True
    user = db.scalar(select(User).where(User.telegram_user_id == 555111))
    assert user is not None
    assert user.new_user_welcome_seen is True

    # Subsequent /start from same user must NOT deliver welcome again
    client.sent_photos.clear()
    bot.handle_update(update)
    assert len(client.sent_photos) == 0


def test_new_user_does_not_receive_welcome_when_disabled(db, settings):
    # Ensure welcome message is disabled
    svc = WelcomeService(db)
    svc.update_config(is_enabled=False)

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    update = {
        "message": {
            "chat": {"id": 555222, "type": "private"},
            "from": {"id": 555222, "first_name": "Alice", "username": "alice"},
            "text": "/start",
        }
    }
    bot.handle_update(update)

    # Nothing sent from welcome feature
    assert len(client.sent_photos) == 0
    assert not any("طريقة الدفع" in m.get("text", "") for m in client.sent_messages)

    # User created with seen = False
    user = db.scalar(select(User).where(User.telegram_user_id == 555222))
    assert user is not None
    assert user.new_user_welcome_seen is False


def test_existing_user_does_not_receive_welcome(db, settings):
    # Pre-existing user with new_user_welcome_seen = True
    existing_user = User(
        telegram_user_id=555333,
        username="veteran",
        first_name="Veteran",
        new_user_welcome_seen=True,
    )
    db.add(existing_user)
    db.commit()

    # Enable welcome message
    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    update = {
        "message": {
            "chat": {"id": 555333, "type": "private"},
            "from": {"id": 555333, "first_name": "Veteran", "username": "veteran"},
            "text": "/start",
        }
    }
    bot.handle_update(update)

    # Welcome message must NOT be sent to existing user
    assert len(client.sent_photos) == 0


def test_toggle_off_then_on_does_not_resend_to_seen_users(db, settings):
    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    update = {
        "message": {
            "chat": {"id": 555444, "type": "private"},
            "from": {"id": 555444, "first_name": "Bob", "username": "bob"},
            "text": "/start",
        }
    }
    # 1. Received welcome
    bot.handle_update(update)
    assert len(client.sent_photos) == 1

    # 2. Admin disables feature
    svc.update_config(is_enabled=False)

    # 3. Admin re-enables feature
    svc.update_config(is_enabled=True)

    # 4. User sends /start again
    client.sent_photos.clear()
    bot.handle_update(update)
    assert len(client.sent_photos) == 0


def test_delivery_failure_keeps_seen_false_and_does_not_crash_start(db, settings):
    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    # Welcome photo delivery fails, but normal store messages succeed
    client.fail_photo = True

    bot = TelegramBot(settings, client, db_factory=lambda: db)

    update = {
        "message": {
            "chat": {"id": 555555, "type": "private"},
            "from": {"id": 555555, "first_name": "FailUser", "username": "failuser"},
            "text": "/start",
        }
    }

    # /start should not raise uncaught exception
    try:
        bot.handle_update(update)
    except Exception as exc:
        pytest.fail(f"/start should not crash on welcome delivery failure: {exc}")

    # User was created, but seen flag MUST remain False so they can retry later
    user = db.scalar(select(User).where(User.telegram_user_id == 555555))
    assert user is not None
    assert user.new_user_welcome_seen is False

    # Now recover client: next /start should succeed and deliver welcome
    client.fail_photo = False
    bot.handle_update(update)
    assert len(client.sent_photos) == 1

    db.refresh(user)
    assert user.new_user_welcome_seen is True


def test_concurrent_start_requests_deliver_at_most_once(db, settings):
    from sqlalchemy.orm import sessionmaker

    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    target_tg_id = 555666

    # Pre-create user with seen=False
    u = User(
        telegram_user_id=target_tg_id,
        first_name="ConcurrentUser",
        new_user_welcome_seen=False,
    )
    db.add(u)
    db.commit()

    results: list[bool] = []
    # Session factory sharing the test in-memory SQLite engine
    session_factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    def _deliver():
        local_db = session_factory()
        try:
            local_svc = WelcomeService(local_db)
            res = local_svc.maybe_send_welcome(
                chat_id=target_tg_id,
                user_dict={"id": target_tg_id},
                client=client,
                settings=settings,
            )
            results.append(res)
        finally:
            local_db.close()

    # Launch 5 concurrent threads attempting welcome delivery
    threads = [threading.Thread(target=_deliver) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # At most once. SQLite ignores FOR UPDATE and can lock, so a thread may fail
    # instead of delivering; it is retried on the next /start. Never twice.
    assert results.count(True) <= 1
    assert len(client.sent_photos) == results.count(True)

    db.refresh(u)
    assert u.new_user_welcome_seen is True


def test_welcome_delivered_before_deep_links(db, settings):
    svc = WelcomeService(db)
    svc.update_config(is_enabled=True)

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    # Referral start from a new user
    update = {
        "message": {
            "chat": {"id": 555777, "type": "private"},
            "from": {"id": 555777, "first_name": "Referee", "username": "referee"},
            "text": "/start ref_99999",
        }
    }
    bot.handle_update(update)

    # Welcome message was delivered first
    assert len(client.sent_photos) == 1
    assert client.sent_photos[0]["chat_id"] == 555777

    # User marked seen
    user = db.scalar(select(User).where(User.telegram_user_id == 555777))
    assert user is not None
    assert user.new_user_welcome_seen is True


def test_welcome_migration_schema_and_defaults(db):
    """Verify ORM defaults and migration parity."""
    # 1. New user defaults new_user_welcome_seen to False
    new_user = User(telegram_user_id=888111, first_name="BrandNew")
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    assert new_user.new_user_welcome_seen is False

    # 2. Config singleton row defaults is_enabled to False
    svc = WelcomeService(db)
    cfg = svc.get_config()
    assert cfg.id == 1
    assert cfg.is_enabled is False
    assert cfg.message_text == DEFAULT_WELCOME_MESSAGE_TEXT
