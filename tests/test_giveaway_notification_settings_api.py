"""tests/test_giveaway_notification_settings_api.py

HTTP API tests for the giveaway notification settings toggle.
Covers:
  - GET /api/v1/admin/giveaways/notifications/settings returns enabled=True by default
  - PATCH to disable succeeds (200, enabled=False, audit log written)
  - PATCH to re-enable succeeds (200, enabled=True)
  - GET reflects the updated value
  - Unauthenticated GET returns 401
  - Unauthenticated PATCH returns 401
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import AdminAuditLog, AdminUser, GiveawayNotificationSettings
from app.services.admin_auth import hash_password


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
def client(db) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="notif_admin",
        email="notif_admin@example.com",
        password_hash=hash_password("NotifPass1!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(client, test_admin):
    """TestClient with valid admin session cookie and CSRF token."""
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "notif_admin", "password": "NotifPass1!"},
    )
    assert resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _mutation_headers(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "missing-csrf")}


# ---------------------------------------------------------------------------


def test_get_settings_unauthenticated(client):
    """Unauthenticated GET must return 401."""
    resp = client.get("/api/v1/admin/giveaways/notifications/settings")
    assert resp.status_code == 401


def test_patch_settings_unauthenticated(client):
    """Unauthenticated PATCH must return 401."""
    resp = client.patch(
        "/api/v1/admin/giveaways/notifications/settings",
        json={"enabled": False},
    )
    assert resp.status_code == 401


def test_get_settings_default_enabled(auth_client, db):
    """GET with valid admin returns enabled=True by default (singleton init)."""
    resp = auth_client.get("/api/v1/admin/giveaways/notifications/settings")
    assert resp.status_code == 200
    data = resp.json()
    assert data["enabled"] is True
    assert "updated_at" in data
    assert "updated_by" in data


def test_patch_disable_notifications(auth_client, db):
    """PATCH enabled=False persists, returns 200, and writes an audit log entry."""
    resp = auth_client.patch(
        "/api/v1/admin/giveaways/notifications/settings",
        json={"enabled": False},
        headers=_mutation_headers(auth_client),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["enabled"] is False
    assert data["updated_by"] == "notif_admin"

    # Verify DB state
    row = db.get(GiveawayNotificationSettings, 1)
    assert row is not None
    assert row.enabled is False

    # Verify audit log was written
    audit = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "GIVEAWAY_NOTIFICATION_SETTINGS_UPDATED"
        )
    )
    assert audit is not None
    assert audit.details["enabled"] is False


def test_patch_reenable_notifications(auth_client, db):
    """PATCH enabled=False then enabled=True correctly toggles back."""
    auth_client.patch(
        "/api/v1/admin/giveaways/notifications/settings",
        json={"enabled": False},
        headers=_mutation_headers(auth_client),
    )
    resp = auth_client.patch(
        "/api/v1/admin/giveaways/notifications/settings",
        json={"enabled": True},
        headers=_mutation_headers(auth_client),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["enabled"] is True

    row = db.get(GiveawayNotificationSettings, 1)
    assert row.enabled is True


def test_get_reflects_patch(auth_client, db):
    """GET after PATCH returns the updated value."""
    auth_client.patch(
        "/api/v1/admin/giveaways/notifications/settings",
        json={"enabled": False},
        headers=_mutation_headers(auth_client),
    )
    resp = auth_client.get("/api/v1/admin/giveaways/notifications/settings")
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
