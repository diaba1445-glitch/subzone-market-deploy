"""tests/test_admin_wallet_adjustments_api.py

Regression tests for Gap 1:
- POST /api/v1/admin/wallets/{wallet_id}/credit (superadmin only)
- POST /api/v1/admin/wallets/{wallet_id}/debit (superadmin only)
- Verification that nonexistent POST /api/v1/admin/customers/{customer_id}/wallet/adjust returns 404
- Validation, idempotency, and role-based access control
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import (
    admin_api_rate_limiter,
    app,
    login_rate_limiter,
    public_rate_limiter,
)
from app.db import get_db
from app.models import AdminUser, User, UserWallet, WalletTransaction
from app.services.admin_auth import hash_password
from app.services.wallet_service import WalletService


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
    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def superadmin_client(client, db) -> TestClient:
    admin = AdminUser(
        username="superadmin_adjust_tester",
        email="superadmin_adjust@example.com",
        password_hash=hash_password("SuperSecret123!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()

    csrf_resp = client.get("/api/v1/admin/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]

    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "superadmin_adjust_tester", "password": "SuperSecret123!"},
    )
    assert login_resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf_token
    return client


@pytest.fixture()
def regular_admin_client(client, db) -> TestClient:
    admin = AdminUser(
        username="regular_admin_adjust_tester",
        email="regular_admin@example.com",
        password_hash=hash_password("AdminSecret123!"),
        role="admin",  # not superadmin
        is_active=True,
    )
    db.add(admin)
    db.commit()

    csrf_resp = client.get("/api/v1/admin/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]

    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "regular_admin_adjust_tester", "password": "AdminSecret123!"},
    )
    assert login_resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf_token
    return client


def _headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": getattr(client, "_csrf", "missing-csrf")}


@pytest.fixture()
def customer_with_wallet(db: Session) -> tuple[User, UserWallet]:
    user = User(
        telegram_user_id=888777666,
        username="adjust_test_customer",
        first_name="Adjust",
        last_name="Test",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(user.id, "EGP")
    # Set initial balance to 100.00
    wallet.balance = Decimal("100.00")
    db.commit()
    db.refresh(wallet)
    return user, wallet


def test_gap1_nonexistent_endpoint_returns_404(superadmin_client, customer_with_wallet):
    """Proves the old contract bug: POST /api/v1/admin/customers/{id}/wallet/adjust does NOT exist (404)."""
    customer, _ = customer_with_wallet
    resp = superadmin_client.post(
        f"/api/v1/admin/customers/{customer.id}/wallet/adjust",
        json={"adjustment_type": "credit", "amount": 50, "reason": "Test adjustment"},
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 404, "Expected 404 for nonexistent path"


def test_superadmin_credit_wallet_success(superadmin_client, customer_with_wallet, db):
    """Credit customer wallet via POST /api/v1/admin/wallets/{wallet_id}/credit."""
    customer, wallet = customer_with_wallet
    initial_balance = wallet.balance

    payload = {
        "amount": 50.25,
        "reason": "Compensation for delay",
        "idempotency_key": "test_credit_001",
    }
    resp = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json=payload,
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["wallet_id"] == wallet.id
    assert data["customer_id"] == customer.id
    assert Decimal(str(data["amount"])) == Decimal("50.25")
    assert Decimal(str(data["new_balance"])) == initial_balance + Decimal("50.25")
    assert data["adjustment_type"] == "ADMIN_CREDIT"
    assert data["reason"] == "Compensation for delay"
    assert "transaction_id" in data

    db.refresh(wallet)
    assert wallet.balance == initial_balance + Decimal("50.25")


def test_superadmin_debit_wallet_success(superadmin_client, customer_with_wallet, db):
    """Debit customer wallet via POST /api/v1/admin/wallets/{wallet_id}/debit."""
    customer, wallet = customer_with_wallet
    initial_balance = wallet.balance

    payload = {
        "amount": 30.00,
        "reason": "Correction of accidental over-credit",
        "idempotency_key": "test_debit_001",
    }
    resp = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/debit",
        json=payload,
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["wallet_id"] == wallet.id
    assert data["customer_id"] == customer.id
    assert Decimal(str(data["amount"])) == Decimal("30.00")
    assert Decimal(str(data["new_balance"])) == initial_balance - Decimal("30.00")
    assert data["adjustment_type"] == "ADMIN_DEBIT"
    assert data["reason"] == "Correction of accidental over-credit"

    db.refresh(wallet)
    assert wallet.balance == initial_balance - Decimal("30.00")


def test_non_superadmin_adjustment_forbidden(regular_admin_client, customer_with_wallet):
    """Non-superadmin admins are rejected with 403 Forbidden."""
    _, wallet = customer_with_wallet
    payload = {"amount": 10.00, "reason": "Attempt by non-superadmin"}

    credit_resp = regular_admin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json=payload,
        headers=_headers(regular_admin_client),
    )
    assert credit_resp.status_code == 403

    debit_resp = regular_admin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/debit",
        json=payload,
        headers=_headers(regular_admin_client),
    )
    assert debit_resp.status_code == 403


def test_debit_insufficient_funds_rejected(superadmin_client, customer_with_wallet):
    """Debit exceeding available balance returns 422."""
    _, wallet = customer_with_wallet
    payload = {
        "amount": 999999.00,  # exceeds balance of 100
        "reason": "Excessive debit attempt",
    }
    resp = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/debit",
        json=payload,
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 422


def test_adjustment_validation_negative_and_empty_reason(superadmin_client, customer_with_wallet):
    """Amount <= 0 or empty reason rejected with 422."""
    _, wallet = customer_with_wallet

    # Negative amount
    resp1 = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json={"amount": -10, "reason": "Negative amount test"},
        headers=_headers(superadmin_client),
    )
    assert resp1.status_code == 422

    # Zero amount
    resp2 = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json={"amount": 0, "reason": "Zero amount test"},
        headers=_headers(superadmin_client),
    )
    assert resp2.status_code == 422

    # Whitespace-only reason
    resp3 = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json={"amount": 10, "reason": "   "},
        headers=_headers(superadmin_client),
    )
    assert resp3.status_code == 422

    # Completely empty reason
    resp4 = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json={"amount": 10, "reason": ""},
        headers=_headers(superadmin_client),
    )
    assert resp4.status_code == 422

    # Reason with leading/trailing whitespace is safely trimmed and accepted
    resp5 = superadmin_client.post(
        f"/api/v1/admin/wallets/{wallet.id}/credit",
        json={"amount": 10, "reason": "  Valid reason with surrounding whitespace  "},
        headers=_headers(superadmin_client),
    )
    assert resp5.status_code == 200
    assert resp5.json()["reason"] == "Valid reason with surrounding whitespace"
