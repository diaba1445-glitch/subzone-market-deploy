"""tests/test_phase8_customer_withdrawal_api.py

Phase 8 — Customer Economy Experience & Notification Delivery:
Automated test suite for Customer EGP Wallet Withdrawal API endpoints:
  - POST /api/v1/market/me/withdrawals (creation & idempotency replay)
  - GET  /api/v1/market/me/withdrawals (list & masking)
  - GET  /api/v1/market/me/withdrawals/{id} (isolation & security)
  - POST /api/v1/market/me/withdrawals/{id}/cancel (lifecycle & balance release)

Validates Guardrails:
  1. Idempotency replay returns identical withdrawal without duplicate charge.
  2. Idempotency conflict (different amount/destination) raises HTTP 409.
  3. Insufficient balance raises HTTP 422.
  4. Amount boundary validation (min 50.00 EGP, max 5000.00 EGP).
  5. Single active withdrawal enforcement (active REQUESTED blocks new request).
  6. Cancellation releases locked balance back to available balance.
  7. Masked destination account: plaintext is never exposed in customer payloads.
  8. Customer isolation: customer A cannot access or cancel customer B's withdrawal.
  9. Sensitive administrative fields (admin_notes, failure_reason, external_payout_reference) are omitted.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.db import Base, get_db
from app.main import app
from app.models import (
    User,
    UserWallet,
    WalletTransaction,
    WithdrawalRequest,
)
from app.services.customer_auth import create_customer_session_token, get_token_secret


@pytest.fixture
def customer_api_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    # Seed Customer A
    user_a = User(
        id=101,
        telegram_user_id=111222333,
        first_name="CustomerA",
        username="cust_a",
    )
    # Seed Customer B
    user_b = User(
        id=102,
        telegram_user_id=444555666,
        first_name="CustomerB",
        username="cust_b",
    )
    session.add_all([user_a, user_b])
    session.flush()

    # Seed Wallets
    wallet_a = UserWallet(
        id=201,
        customer_id=101,
        currency="EGP",
        balance=Decimal("2000.00"),
        locked_balance=Decimal("0.00"),
        total_earned=Decimal("2000.00"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    wallet_b = UserWallet(
        id=202,
        customer_id=102,
        currency="EGP",
        balance=Decimal("100.00"),
        locked_balance=Decimal("0.00"),
        total_earned=Decimal("100.00"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    session.add_all([wallet_a, wallet_b])
    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def test_client_and_auth(customer_api_db: Session):
    def override_get_db():
        try:
            yield customer_api_db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db

    settings = get_settings()
    secret = get_token_secret(settings)

    from app.main import public_rate_limiter
    public_rate_limiter.reset()

    token_a = create_customer_session_token(
        telegram_user_id=111222333,
        user_id=101,
        secret_key=secret,
        ttl_seconds=3600,
    )
    token_b = create_customer_session_token(
        telegram_user_id=444555666,
        user_id=102,
        secret_key=secret,
        ttl_seconds=3600,
    )

    client = TestClient(app)
    yield client, token_a, token_b

    app.dependency_overrides.clear()


def test_create_withdrawal_and_idempotency_replay(test_client_and_auth):
    """Customer submits withdrawal and retries with exact same idempotency key: receives original withdrawal."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    payload = {
        "amount": 250.00,
        "destination_type": "vodafone_cash",
        "destination_account": "01012345678",
        "idempotency_key": "idemp-test-unique-001",
    }

    # 1. First submission
    resp1 = client.post("/api/v1/market/me/withdrawals", json=payload, headers=headers)
    assert resp1.status_code == 201
    data1 = resp1.json()
    assert data1["amount"] == "250.00"
    assert data1["status"] == "REQUESTED"
    assert data1["destination_account"] == "010****5678"  # Masked!
    assert "admin_notes" not in data1
    assert "failure_reason" not in data1
    assert "external_payout_reference" not in data1

    # 2. Replay with identical idempotency key and params
    resp2 = client.post("/api/v1/market/me/withdrawals", json=payload, headers=headers)
    assert resp2.status_code == 201
    data2 = resp2.json()
    assert data2["id"] == data1["id"]
    assert data2["internal_withdrawal_id"] == data1["internal_withdrawal_id"]


def test_create_withdrawal_idempotency_conflict(test_client_and_auth):
    """Submitting same idempotency key with different parameters raises HTTP 409 Conflict."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    payload1 = {
        "amount": 200.00,
        "destination_type": "vodafone_cash",
        "destination_account": "01012345678",
        "idempotency_key": "idemp-test-conflict-001",
    }
    resp1 = client.post("/api/v1/market/me/withdrawals", json=payload1, headers=headers)
    assert resp1.status_code == 201

    payload2 = {
        "amount": 300.00,  # Different amount!
        "destination_type": "vodafone_cash",
        "destination_account": "01012345678",
        "idempotency_key": "idemp-test-conflict-001",
    }
    resp2 = client.post("/api/v1/market/me/withdrawals", json=payload2, headers=headers)
    assert resp2.status_code == 409


def test_create_withdrawal_insufficient_funds(test_client_and_auth):
    """Submitting amount greater than available balance raises HTTP 422."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    payload = {
        "amount": 3000.00,  # User A only has 2000.00
        "destination_type": "vodafone_cash",
        "destination_account": "01012345678",
        "idempotency_key": "idemp-test-insufficient-001",
    }
    resp = client.post("/api/v1/market/me/withdrawals", json=payload, headers=headers)
    assert resp.status_code == 422
    assert "insufficient" in resp.json()["detail"].lower()


def test_create_withdrawal_amount_bounds(test_client_and_auth):
    """Amounts below 50.00 EGP or above 5000.00 EGP raise HTTP 422."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    # Below 50
    resp_low = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 40.00,
            "destination_type": "vodafone_cash",
            "destination_account": "01012345678",
            "idempotency_key": "idemp-low-001",
        },
        headers=headers,
    )
    assert resp_low.status_code == 422

    # Above 5000
    resp_high = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 6000.00,
            "destination_type": "vodafone_cash",
            "destination_account": "01012345678",
            "idempotency_key": "idemp-high-001",
        },
        headers=headers,
    )
    assert resp_high.status_code == 422


def test_single_active_withdrawal_rule(test_client_and_auth):
    """Customer cannot have two active withdrawals simultaneously."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    resp1 = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 100.00,
            "destination_type": "vodafone_cash",
            "destination_account": "01012345678",
            "idempotency_key": "idemp-single-1",
        },
        headers=headers,
    )
    assert resp1.status_code == 201

    # Second active request
    resp2 = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 100.00,
            "destination_type": "vodafone_cash",
            "destination_account": "01012345678",
            "idempotency_key": "idemp-single-2",
        },
        headers=headers,
    )
    assert resp2.status_code == 422
    assert "active withdrawal" in resp2.json()["detail"].lower()


def test_cancel_withdrawal_releases_locked_balance(test_client_and_auth, customer_api_db: Session):
    """Cancelling a REQUESTED withdrawal changes status to CANCELLED and unlocks wallet balance."""
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    # Initial wallet: 2000.00 balance, 0.00 locked
    resp1 = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 500.00,
            "destination_type": "vodafone_cash",
            "destination_account": "01012345678",
            "idempotency_key": "idemp-cancel-001",
        },
        headers=headers,
    )
    assert resp1.status_code == 201
    w_id = resp1.json()["id"]

    # Verify wallet has 500 locked
    customer_api_db.expire_all()
    wallet = customer_api_db.get(UserWallet, 201)
    assert wallet.balance == Decimal("1500.00")
    assert wallet.locked_balance == Decimal("500.00")

    # Cancel withdrawal
    cancel_resp = client.post(f"/api/v1/market/me/withdrawals/{w_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200
    cancel_data = cancel_resp.json()
    assert cancel_data["status"] == "CANCELLED"

    # Verify balance was returned to available
    customer_api_db.expire_all()
    wallet = customer_api_db.get(UserWallet, 201)
    assert wallet.balance == Decimal("2000.00")
    assert wallet.locked_balance == Decimal("0.00")


def test_customer_isolation_and_masking(test_client_and_auth):
    """Customer B cannot view or cancel Customer A's withdrawal."""
    client, token_a, token_b = test_client_and_auth
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    resp1 = client.post(
        "/api/v1/market/me/withdrawals",
        json={
            "amount": 100.00,
            "destination_type": "instapay",
            "destination_account": "customer.a@instapay",
            "idempotency_key": "idemp-iso-001",
        },
        headers=headers_a,
    )
    assert resp1.status_code == 201
    w_id = resp1.json()["id"]

    # Customer B attempts to view Customer A's withdrawal
    resp_b_view = client.get(f"/api/v1/market/me/withdrawals/{w_id}", headers=headers_b)
    assert resp_b_view.status_code == 404

    # Customer B attempts to cancel Customer A's withdrawal
    resp_b_cancel = client.post(f"/api/v1/market/me/withdrawals/{w_id}/cancel", headers=headers_b)
    assert resp_b_cancel.status_code == 404

    # Customer A lists withdrawals: gets masked destination account
    resp_a_list = client.get("/api/v1/market/me/withdrawals", headers=headers_a)
    assert resp_a_list.status_code == 200
    list_data = resp_a_list.json()
    assert list_data["total"] == 1
    item = list_data["items"][0]
    assert item["id"] == w_id
    assert item["destination_account"] == "c***a@instapay"
    assert "admin_notes" not in item
