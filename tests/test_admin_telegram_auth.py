"""Comprehensive test suite for Telegram → Admin Dashboard One-Click Login.

Covers:
  1. Service-to-service ticket creation requiring ADMIN_API_KEY.
  2. Browser session cookies rejected from ticket creation endpoint.
  3. Authorized Telegram admin verification.
  4. Unauthorized Telegram user rejection.
  5. Deterministic AdminUser mapping (no arbitrary fallback).
  6. Deactivated AdminUser rejection.
  7. URL fragment formatting (#ticket=...).
  8. Ticket exchange sets HttpOnly subzone_admin_session and CSRF cookies.
  9. Created session works with GET /api/v1/admin/auth/me.
 10. Single-use enforcement (second exchange fails with 401).
 11. Expiration enforcement (past expires_at fails with 401).
 12. Invalid or random ticket rejection (401).
 13. Revoked Telegram admin authorization rejection during exchange (403).
 14. Inactive AdminUser rejection during exchange (403).
 15. Concurrent double-exchange race safety (only one session created).
 16. Raw ticket is never stored in DB (only SHA-256 hash).
 17. Raw ticket is never logged in audit trail.
 18. Existing password login (/login) remains functional.
 19. Telegram bot _show_admin_menu shows "🖥 لوحة التحكم" URL button with fragment.
 20. Telegram bot callback and commands work for admin and reject non-admin.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import AdminAuditLog, AdminSession, AdminTelegramLoginTicket, AdminUser
from app.services.admin_auth import (
    create_session,
    create_telegram_login_ticket,
    exchange_telegram_login_ticket,
    hash_password,
    hash_telegram_ticket,
)
from app.telegram import TelegramBot, keyboard


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture()
def custom_settings() -> Settings:
    return Settings(
        admin_api_key="super_secret_internal_key",
        admin_telegram_ids=[777888999],
        admin_dashboard_url="https://genuine-serenity-production.up.railway.app",
        telegram_login_ticket_ttl_seconds=90,
        admin_bootstrap_username="testadmin",
        admin_bootstrap_password="SuperSecretPassword123!",
        admin_session_max_age_seconds=86400,
        admin_cookie_secure=False,
        admin_cookie_samesite="lax",
    )


@pytest.fixture()
def mapped_admin_user(db) -> AdminUser:
    admin = AdminUser(
        username="mapped_admin",
        email="mapped@example.com",
        password_hash=hash_password("SuperSecret123!"),
        role="superadmin",
        is_active=True,
        telegram_user_id=777888999,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db, custom_settings) -> TestClient:
    from app.config import get_settings

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: custom_settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# ===========================================================================
# 1. Service-to-Service Ticket Issuance Tests
# ===========================================================================


def test_authorized_telegram_admin_can_obtain_ticket(client, mapped_admin_user, custom_settings):
    """Authorized Telegram admin with mapped AdminUser obtains ticket via ADMIN_API_KEY."""
    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        headers={"X-Admin-Key": custom_settings.admin_api_key},
        json={"telegram_user_id": 777888999},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "ticket" in data
    assert data["expires_in_seconds"] == 90
    assert "dashboard_login_url" in data
    # Verify URL fragment is used: #ticket=
    assert data["dashboard_login_url"].startswith("https://genuine-serenity-production.up.railway.app/telegram-auth#ticket=")
    assert data["ticket"] in data["dashboard_login_url"]


def test_ticket_creation_requires_service_api_key(client, mapped_admin_user):
    """Unauthenticated request without ADMIN_API_KEY is rejected."""
    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        json={"telegram_user_id": 777888999},
    )
    assert resp.status_code == 401


def test_browser_session_cookie_cannot_create_tickets(client, mapped_admin_user, db, custom_settings):
    """Browser session cookie is explicitly rejected from calling the service-to-service endpoint."""
    _sess, raw_token = create_session(db, mapped_admin_user)
    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        cookies={custom_settings.admin_session_cookie_name: raw_token},
        headers={"X-Admin-Key": custom_settings.admin_api_key},
        json={"telegram_user_id": 777888999},
    )
    # Must reject browser session cookies
    assert resp.status_code == 403
    assert "Session cookies cannot be used" in resp.json()["detail"]


def test_unauthorized_telegram_user_cannot_obtain_ticket(client, mapped_admin_user, custom_settings):
    """Telegram user not in admin_telegram_ids is rejected with 403."""
    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        headers={"X-Admin-Key": custom_settings.admin_api_key},
        json={"telegram_user_id": 999999999},
    )
    assert resp.status_code == 403
    assert "not an authorized administrator" in resp.json()["detail"]


def test_unmapped_telegram_admin_cannot_obtain_ticket(client, custom_settings):
    """Authorized Telegram admin without an active mapped AdminUser is rejected with 403."""
    # 777888999 is authorized in settings, but no AdminUser has this telegram_user_id
    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        headers={"X-Admin-Key": custom_settings.admin_api_key},
        json={"telegram_user_id": 777888999},
    )
    assert resp.status_code == 403
    assert "No active administrator account mapped" in resp.json()["detail"]


def test_deactivated_admin_cannot_obtain_ticket(client, db, custom_settings):
    """Telegram admin mapped to an inactive AdminUser is rejected with 403."""
    inactive = AdminUser(
        username="inactive_tg_admin",
        password_hash=hash_password("pw"),
        role="superadmin",
        is_active=False,
        telegram_user_id=777888999,
    )
    db.add(inactive)
    db.commit()

    resp = client.post(
        "/api/v1/admin/auth/telegram/ticket",
        headers={"X-Admin-Key": custom_settings.admin_api_key},
        json={"telegram_user_id": 777888999},
    )
    assert resp.status_code == 403


# ===========================================================================
# 2. Ticket Exchange Tests
# ===========================================================================


def test_valid_ticket_exchanges_successfully(client, mapped_admin_user, custom_settings, db):
    """Valid ticket exchanges for standard AdminSession, sets cookies, and returns user info."""
    _rec, raw_ticket, url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    assert "#ticket=" in url

    resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["username"] == mapped_admin_user.username
    assert data["id"] == mapped_admin_user.id
    assert data["is_active"] is True

    # Verify cookies
    assert custom_settings.admin_session_cookie_name in resp.cookies
    assert "subzone_csrf_token" in resp.cookies

    # Verify standard session was created in DB
    session_count = len(list(db.scalars(select(AdminSession).where(AdminSession.admin_user_id == mapped_admin_user.id))))
    assert session_count >= 1


def test_session_works_with_auth_me(client, mapped_admin_user, custom_settings, db):
    """Cookies from successful ticket exchange allow access to /api/v1/admin/auth/me."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    exchange_resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert exchange_resp.status_code == 200

    # Call /auth/me with the received session cookie
    me_resp = client.get(
        "/api/v1/admin/auth/me",
        cookies=exchange_resp.cookies,
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == mapped_admin_user.username


def test_ticket_cannot_be_reused(client, mapped_admin_user, custom_settings, db):
    """Ticket is strictly single-use; subsequent exchange attempts return 401."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    # First exchange succeeds
    resp1 = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp1.status_code == 200

    # Second exchange with same ticket must fail
    resp2 = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp2.status_code == 401
    assert "Invalid, expired, or already used" in resp2.json()["detail"]


def test_expired_ticket_rejected(client, mapped_admin_user, custom_settings, db):
    """Ticket with expires_at in the past is rejected with 401."""
    now = datetime.now(UTC)
    raw_ticket = secrets.token_urlsafe(32)
    ticket_hash = hash_telegram_ticket(raw_ticket)

    ticket_rec = AdminTelegramLoginTicket(
        ticket_hash=ticket_hash,
        telegram_user_id=777888999,
        admin_user_id=mapped_admin_user.id,
        created_at=now - timedelta(seconds=200),
        expires_at=now - timedelta(seconds=10),
        used_at=None,
    )
    db.add(ticket_rec)
    db.commit()

    resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp.status_code == 401


def test_invalid_random_ticket_rejected(client):
    """Non-existent or random ticket returns 401."""
    resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": "completely_random_ticket_that_does_not_exist"},
    )
    assert resp.status_code == 401


def test_admin_authorization_revoked_after_ticket_creation(client, mapped_admin_user, custom_settings, db):
    """If Telegram user is removed from settings between ticket creation and exchange, exchange is rejected with 403."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    # Revoke admin authorization in settings
    custom_settings.admin_telegram_ids = []

    resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp.status_code == 403
    assert "revoked" in resp.json()["detail"]


def test_admin_user_deactivated_after_ticket_creation(client, mapped_admin_user, custom_settings, db):
    """If AdminUser is deactivated after ticket creation, exchange is rejected with 403."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    # Deactivate admin account
    mapped_admin_user.is_active = False
    db.commit()

    resp = client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    assert resp.status_code == 403
    assert "inactive" in resp.json()["detail"]


# ===========================================================================
# 3. Security, Storage & Audit Integrity Tests
# ===========================================================================


def test_raw_ticket_never_stored_in_database(client, mapped_admin_user, custom_settings, db):
    """Verify raw ticket is never saved in plaintext; only SHA-256 hash is in DB."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    # Query database directly
    records = list(db.scalars(select(AdminTelegramLoginTicket)))
    assert len(records) == 1
    stored = records[0]

    # Raw ticket must not match stored hash
    assert stored.ticket_hash != raw_ticket
    # Must equal SHA-256
    expected_hash = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
    assert stored.ticket_hash == expected_hash


def test_raw_ticket_never_logged_in_audit_log(client, mapped_admin_user, custom_settings, db):
    """Verify neither successful nor failed ticket exchanges leak raw tickets into audit logs."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )
    # Exchange
    client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )
    # Attempt second exchange (failed attempt)
    client.post(
        "/api/v1/admin/auth/telegram/exchange",
        json={"ticket": raw_ticket},
    )

    # Inspect all audit logs
    audit_entries = list(db.scalars(select(AdminAuditLog)))
    for log_entry in audit_entries:
        details_str = str(log_entry.details or {})
        assert raw_ticket not in details_str
        assert raw_ticket not in (log_entry.resource_id or "")


def test_existing_username_password_login_works(client, mapped_admin_user, custom_settings):
    """Existing password login remains 100% functional and untouched."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "mapped_admin", "password": "SuperSecret123!"},
    )
    assert resp.status_code == 200
    assert resp.json()["username"] == "mapped_admin"
    assert custom_settings.admin_session_cookie_name in resp.cookies


# ===========================================================================
# 4. Concurrency & Race-Condition Tests
# ===========================================================================


def test_concurrent_double_exchange_only_succeeds_once(mapped_admin_user, custom_settings, db):
    """Two concurrent exchange attempts with the same ticket result in exactly 1 success and 1 failure."""
    _rec, raw_ticket, _url = create_telegram_login_ticket(
        db=db,
        telegram_user_id=777888999,
        settings=custom_settings,
    )

    results = []
    errors = []

    def run_exchange():
        from sqlalchemy.orm import Session
        thread_db = Session(bind=db.get_bind())
        try:
            sess, token, user = exchange_telegram_login_ticket(
                db=thread_db,
                raw_ticket=raw_ticket,
                settings=custom_settings,
            )
            results.append(sess)
        except Exception as e:
            errors.append(e)
        finally:
            thread_db.close()

    # Execute in 2 concurrent threads
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(run_exchange)
        f2 = executor.submit(run_exchange)
        f1.result()
        f2.result()

    # Exactly 1 must succeed and 1 must fail
    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)


# ===========================================================================
# 5. Telegram Bot UI & Command Tests
# ===========================================================================


def test_telegram_bot_admin_menu_button(custom_settings, mapped_admin_user, db):
    """Authorized admin sees '🖥 لوحة التحكم' URL button with fragment; non-admin does not."""
    client_mock = MagicMock()
    bot = TelegramBot(settings=custom_settings, client=client_mock, db_factory=lambda: db)

    # 1. Admin renders menu
    bot._show_admin_menu(chat_id=123, admin_uid=777888999)
    assert client_mock.send_message.called
    _chat_id, _text, reply_markup = client_mock.send_message.call_args[0]
    inline_keyboard = reply_markup["inline_keyboard"]

    # Flatten buttons to find dashboard button
    all_buttons = [btn for row in inline_keyboard for btn in row]
    dashboard_buttons = [b for b in all_buttons if b["text"] == "🖥 لوحة التحكم"]
    assert len(dashboard_buttons) == 1
    dash_btn = dashboard_buttons[0]
    web_app_url = dash_btn.get("web_app", {}).get("url") or dash_btn.get("url")
    assert web_app_url is not None
    assert web_app_url.startswith("https://genuine-serenity-production.up.railway.app/telegram-auth")
    assert "ticket=" in web_app_url

    # 2. Non-admin renders menu (or without admin_uid)
    client_mock.reset_mock()
    bot._show_admin_menu(chat_id=123, admin_uid=111222333)
    _chat_id, _text, reply_markup = client_mock.send_message.call_args[0]
    non_admin_buttons = [btn for row in reply_markup["inline_keyboard"] for btn in row]
    assert not any(b["text"] == "🖥 لوحة التحكم" for b in non_admin_buttons)


def test_telegram_bot_dashboard_command(custom_settings, mapped_admin_user, db):
    """Telegram /dashboard command generates one-click login button for admin and rejects non-admin."""
    client_mock = MagicMock()
    bot = TelegramBot(settings=custom_settings, client=client_mock, db_factory=lambda: db)

    # Authorized admin runs /dashboard
    bot._handle_command(db, chat_id=123, user={"id": 777888999}, text="/dashboard")
    assert client_mock.send_message.called
    _chat_id, text, reply_markup = client_mock.send_message.call_args[0]
    assert "لوحة التحكم" in text
    btn = reply_markup["inline_keyboard"][0][0]
    web_app_url = btn.get("web_app", {}).get("url") or btn.get("url")
    assert web_app_url is not None
    assert web_app_url.startswith("https://genuine-serenity-production.up.railway.app/telegram-auth")
    assert "ticket=" in web_app_url

    # Non-admin runs /dashboard -> ignored or not processed as admin command
    client_mock.reset_mock()
    bot._handle_command(db, chat_id=123, user={"id": 999999}, text="/dashboard")
    # Command does not execute admin dashboard flow
    assert not client_mock.send_message.called or "لوحة التحكم" not in str(client_mock.send_message.call_args)
