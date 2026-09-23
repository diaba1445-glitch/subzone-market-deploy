"""Automated test suite for Phase 1: Admin Authentication, Authorization, Security, CORS, CSRF, Rate Limiting, and Audit Logging."""
from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import AdminAuditLog, AdminSession, AdminUser
from app.services.admin_audit import log_admin_audit, sanitize_audit_details
from app.services.admin_auth import (
    bootstrap_admin_user,
    create_session,
    hash_password,
    hash_session_token,
    invalidate_session,
    validate_session_token,
    verify_password,
)


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """Reset in-memory rate limiters between tests to ensure test isolation."""
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture()
def test_admin(db) -> AdminUser:
    """Create a verified test admin user."""
    admin = AdminUser(
        username="testadmin",
        email="admin@example.com",
        password_hash=hash_password("SuperSecret123!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def inactive_admin(db) -> AdminUser:
    """Create an inactive test admin user."""
    admin = AdminUser(
        username="inactiveadmin",
        email="inactive@example.com",
        password_hash=hash_password("SuperSecret123!"),
        role="admin",
        is_active=False,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db) -> TestClient:
    """TestClient wired with database dependency override."""
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


# ===========================================================================
# 1. Authentication Tests
# ===========================================================================


def test_password_hashing_and_verification():
    """Verify password hashing produces bcrypt hashes and checks accurately."""
    pw = "P@ssw0rdSecure!2026"
    hashed = hash_password(pw)
    assert hashed != pw
    assert hashed.startswith("$2b$") or hashed.startswith("$2a$")
    assert verify_password(pw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password(pw, "") is False


def test_admin_login_success(client, test_admin, db):
    """Test valid admin login returns sanitized profile, HttpOnly session cookie, and CSRF cookie."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    assert resp.status_code == 200
    data = resp.json()

    # Sanitized admin fields
    assert data["id"] == test_admin.id
    assert data["username"] == "testadmin"
    assert data["email"] == "admin@example.com"
    assert data["role"] == "superadmin"
    assert data["is_active"] is True
    assert "password" not in data
    assert "password_hash" not in data

    # Verify cookies
    cookies = resp.cookies
    assert "subzone_admin_session" in cookies
    assert "subzone_csrf_token" in cookies

    # Verify session persisted in DB with hashed token
    session_rec = db.scalar(select(AdminSession).where(AdminSession.admin_user_id == test_admin.id))
    assert session_rec is not None
    assert session_rec.session_token_hash == hash_session_token(cookies["subzone_admin_session"])

    exp = session_rec.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    assert exp > datetime.now(UTC)

    # Verify audit log recorded
    audit = db.scalar(
        select(AdminAuditLog)
        .where(AdminAuditLog.action == "ADMIN_LOGIN_SUCCESS", AdminAuditLog.admin_user_id == test_admin.id)
    )
    assert audit is not None
    assert audit.resource_type == "auth"


def test_admin_login_invalid_password(client, test_admin, db):
    """Test login with incorrect password returns 401 and records audit log."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "IncorrectPassword!"},
    )
    assert resp.status_code == 401
    assert "subzone_admin_session" not in resp.cookies
    assert resp.json()["detail"] == "Invalid username or password"

    audit = db.scalar(
        select(AdminAuditLog)
        .where(AdminAuditLog.action == "ADMIN_LOGIN_FAILURE", AdminAuditLog.resource_id == "testadmin")
    )
    assert audit is not None
    assert audit.details.get("reason") == "invalid_credentials"


def test_admin_login_nonexistent_user(client, db):
    """Test login with non-existent user returns 401 with generic error message."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "nonexistent_admin", "password": "AnyPassword!"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid username or password"


def test_admin_login_inactive_user(client, inactive_admin, db):
    """Test login with deactivated admin returns 403."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "inactiveadmin", "password": "SuperSecret123!"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Account is deactivated"


def test_admin_logout(client, test_admin, db):
    """Test logout invalidates session in DB and clears cookies."""
    # Login first
    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    session_token = login_resp.cookies["subzone_admin_session"]
    csrf_token = login_resp.cookies["subzone_csrf_token"]

    # Verify session exists in DB
    token_hash = hash_session_token(session_token)
    assert db.scalar(select(AdminSession).where(AdminSession.session_token_hash == token_hash)) is not None

    # Call logout with CSRF token
    logout_resp = client.post(
        "/api/v1/admin/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json()["status"] == "ok"

    # Session must be deleted from DB
    assert db.scalar(select(AdminSession).where(AdminSession.session_token_hash == token_hash)) is None

    # Audit log recorded
    audit = db.scalar(
        select(AdminAuditLog).where(AdminAuditLog.action == "ADMIN_LOGOUT")
    )
    assert audit is not None


def test_admin_me_authenticated(client, test_admin):
    """Test /me returns profile for authenticated administrator."""
    # Login
    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    assert login_resp.status_code == 200

    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 200
    data = resp.json()
    assert data["username"] == "testadmin"
    assert data["role"] == "superadmin"
    assert "password_hash" not in data


def test_admin_session_expiration(client, test_admin, db):
    """Test that expired session cookies are rejected with 401."""
    # Create expired session directly in DB
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)
    now = datetime.now(UTC)
    expired_session = AdminSession(
        session_token_hash=token_hash,
        admin_user_id=test_admin.id,
        created_at=now - timedelta(days=10),
        expires_at=now - timedelta(seconds=1),  # Expired
        last_seen_at=now - timedelta(days=10),
    )
    db.add(expired_session)
    db.commit()

    # Attempt to access /me with expired session cookie
    client.cookies.set("subzone_admin_session", raw_token)
    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid or expired session"


# ===========================================================================
# 2. Authorization Dependency Tests
# ===========================================================================


def test_require_admin_no_session(client):
    """Accessing protected admin route without credentials returns 401."""
    client.cookies.clear()
    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Not authenticated"


def test_require_admin_invalid_cookie(client):
    """Accessing protected admin route with forged/invalid cookie returns 401."""
    client.cookies.set("subzone_admin_session", "invalid_forged_token_12345")
    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid or expired session"


def test_require_admin_inactive_admin_blocked(client, inactive_admin, db):
    """Accessing protected admin route with session belonging to deactivated admin returns 403."""
    session_rec, raw_token = create_session(db, inactive_admin)
    client.cookies.set("subzone_admin_session", raw_token)
    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Account is deactivated"


def test_admin_api_key_backward_compatibility(client, monkeypatch):
    """Service-to-service automation using ADMIN_API_KEY header continues to work."""
    from app.config import get_settings
    orig_settings = get_settings()
    monkeypatch.setattr(orig_settings, "admin_api_key", "secret_key_for_services_99")

    # Access /api/v1/admin/auth/me using Bearer token
    resp = client.get(
        "/api/v1/admin/auth/me",
        headers={"Authorization": "Bearer secret_key_for_services_99"},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "superadmin"

    # Access using X-Admin-Key header
    resp2 = client.get(
        "/api/v1/admin/auth/me",
        headers={"X-Admin-Key": "secret_key_for_services_99"},
    )
    assert resp2.status_code == 200


# ===========================================================================
# 3. Security, CORS, and CSRF Tests
# ===========================================================================


def test_cookie_security_attributes(client, test_admin):
    """Verify HttpOnly, Path, and security properties of the session cookie."""
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    set_cookies = " ".join(resp.headers.get_list("set-cookie"))
    assert "subzone_admin_session=" in set_cookies
    assert "HttpOnly" in set_cookies
    assert "Path=/" in set_cookies
    assert "samesite=lax" in set_cookies.lower()


def test_cors_allowed_origin(client):
    """Verify CORS headers are returned for configured dashboard origins."""
    resp = client.options(
        "/api/v1/admin/auth/login",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_cors_rejected_origin(client):
    """Verify CORS headers are NOT granted to unauthorized origins."""
    resp = client.options(
        "/api/v1/admin/auth/login",
        headers={
            "Origin": "https://malicious-site.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.headers.get("access-control-allow-origin") != "https://malicious-site.com"


def test_csrf_protection_on_mutation(client, test_admin, db):
    """State-changing requests with session cookie require matching X-CSRF-Token."""
    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    csrf_token = login_resp.cookies["subzone_csrf_token"]

    # Mutation without X-CSRF-Token header -> 403
    resp_no_csrf = client.post("/api/v1/admin/auth/logout")
    assert resp_no_csrf.status_code == 403
    assert "CSRF validation failed" in resp_no_csrf.json()["detail"]

    # Mutation with invalid X-CSRF-Token header -> 403
    resp_wrong_csrf = client.post(
        "/api/v1/admin/auth/logout",
        headers={"X-CSRF-Token": "wrong_token_value"},
    )
    assert resp_wrong_csrf.status_code == 403

    # Mutation with matching X-CSRF-Token header -> 200
    resp_valid_csrf = client.post(
        "/api/v1/admin/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert resp_valid_csrf.status_code == 200


def test_csrf_origin_header_validation(client, test_admin, db):
    """Verify Origin header matching against allowed origins and admin_dashboard_url."""
    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    csrf_token = login_resp.cookies["subzone_csrf_token"]

    # 1. Origin matching admin_dashboard_url -> 200
    resp_valid_origin = client.post(
        "/api/v1/admin/auth/logout",
        headers={
            "X-CSRF-Token": csrf_token,
            "Origin": "https://admin-dashboard-production-62ce.up.railway.app",
        },
    )
    assert resp_valid_origin.status_code == 200

    # Log in again for next check
    login_resp2 = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    csrf_token2 = login_resp2.cookies["subzone_csrf_token"]

    # 2. Origin from unauthorized domain -> 403 Cross-origin request rejected
    resp_invalid_origin = client.post(
        "/api/v1/admin/auth/logout",
        headers={
            "X-CSRF-Token": csrf_token2,
            "Origin": "https://attacker-domain.com",
        },
    )
    assert resp_invalid_origin.status_code == 403
    assert "Cross-origin request rejected" in resp_invalid_origin.json()["detail"]


def test_csrf_token_endpoint(client):
    """Verify /csrf endpoint supplies a valid CSRF token."""
    resp = client.get("/api/v1/admin/auth/csrf")
    assert resp.status_code == 200
    data = resp.json()
    assert "csrf_token" in data
    assert len(data["csrf_token"]) > 16
    assert "subzone_csrf_token" in resp.cookies


# ===========================================================================
# 4. Rate Limiting Tests
# ===========================================================================


def test_login_rate_limiting_brute_force(client):
    """Verify login endpoint throttles after exceeding the login limit."""
    test_ip = "192.168.100.50"

    # Send 5 attempts (allowed)
    for i in range(5):
        resp = client.post(
            "/api/v1/admin/auth/login",
            json={"username": "user", "password": f"pwd{i}"},
            headers={"x-forwarded-for": test_ip},
        )
        assert resp.status_code in (401, 403, 422)

    # 6th attempt should be rate limited (429)
    resp_blocked = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "user", "password": "pwd_blocked"},
        headers={"x-forwarded-for": test_ip},
    )
    assert resp_blocked.status_code == 429
    assert "Too many login attempts" in resp_blocked.json()["detail"]


def test_admin_api_higher_rate_limit(client, test_admin):
    """Verify authenticated admin requests have higher rate limit quota (120 req/window)."""
    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin", "password": "SuperSecret123!"},
    )
    assert login_resp.status_code == 200
    test_ip = "192.168.200.75"

    # Send 25 requests (which would fail under 20-req public limit)
    for _ in range(25):
        resp = client.get("/api/v1/admin/auth/me", headers={"x-forwarded-for": test_ip})
        assert resp.status_code == 200


# ===========================================================================
# 5. Audit Logging Tests
# ===========================================================================


def test_audit_log_redacts_sensitive_keys(db):
    """Verify sanitize_audit_details strips passwords, hashes, and secrets."""
    raw_details = {
        "username": "admin",
        "password": "PlainTextPassword123",
        "password_hash": "$2b$12$...",
        "token": "secret_session_token",
        "secret": "my_secret_value",
        "safe_field": 42,
    }
    sanitized = sanitize_audit_details(raw_details)
    assert sanitized["username"] == "admin"
    assert sanitized["password"] == "[REDACTED]"
    assert sanitized["password_hash"] == "[REDACTED]"
    assert sanitized["token"] == "[REDACTED]"
    assert sanitized["secret"] == "[REDACTED]"
    assert sanitized["safe_field"] == 42


def test_log_admin_audit_persists_correctly(db, test_admin):
    """Verify log_admin_audit creates database record with proper fields."""
    entry = log_admin_audit(
        db=db,
        action="TEST_ACTION",
        admin_user_id=test_admin.id,
        resource_type="test_resource",
        resource_id="123",
        details={"info": "sample", "password": "secret_value"},
        ip_address="127.0.0.1",
    )
    assert entry is not None
    assert entry.id is not None
    assert entry.action == "TEST_ACTION"
    assert entry.admin_user_id == test_admin.id
    assert entry.details["password"] == "[REDACTED]"
    assert entry.ip_address == "127.0.0.1"


# ===========================================================================
# 6. Admin Bootstrap Tests
# ===========================================================================


def test_admin_bootstrap_creates_admin_idempotently(db):
    """Verify bootstrap_admin_user creates an admin when configured and skips when existing."""
    settings = Settings(
        admin_bootstrap_username="bootstrap_superadmin",
        admin_bootstrap_password="InitialSecurePassword2026!",
        admin_bootstrap_role="superadmin",
    )

    # First run: creates admin
    admin = bootstrap_admin_user(db, settings)
    assert admin is not None
    assert admin.username == "bootstrap_superadmin"
    assert verify_password("InitialSecurePassword2026!", admin.password_hash) is True
    assert admin.role == "superadmin"

    # Second run: returns existing admin without modifying
    admin_again = bootstrap_admin_user(db, settings)
    assert admin_again.id == admin.id


# ===========================================================================
# 7. Latent Bug Fix Verification
# ===========================================================================


def test_api_get_supplier_provider_import():
    """Verify that get_supplier_provider is properly imported in app.api."""
    import app.api as api_module
    assert hasattr(api_module, "get_supplier_provider")
    assert callable(api_module.get_supplier_provider)
