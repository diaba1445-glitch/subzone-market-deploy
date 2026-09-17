"""tests/test_phase7a_history_api.py

Automated tests for Phase 7A Customer Wallet History API:
  - GET /api/v1/market/me/wallet/history
  - Customer isolation: Customer A only sees their own transactions
  - Signed amount formatting: negative for debits (STORE_PURCHASE), positive for credits (ORDER_REFUND, ADMIN_CREDIT)
  - Arabic localized display labels
  - Page/page_size pagination and newest-first ordering (wallet_sequence DESC)
  - Unauthorized requests return 401
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.main import app, public_rate_limiter, admin_api_rate_limiter, login_rate_limiter
from app.models import User
from app.services.customer_auth import create_customer_session_token, get_token_secret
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
def client(db: Session, settings: Settings) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def customers(db: Session):
    user_a = User(
        id=701,
        telegram_user_id=111222333,
        username="customer_a",
        first_name="Alice",
    )
    user_b = User(
        id=702,
        telegram_user_id=444555666,
        username="customer_b",
        first_name="Bob",
    )
    db.add_all([user_a, user_b])
    db.commit()
    return {"a": user_a, "b": user_b}


def test_customer_wallet_history_isolation_and_auth(
    client: TestClient,
    db: Session,
    customers: dict,
    settings: Settings,
):
    """Customer A only sees their own wallet history; unauthorized requests are rejected with 401."""
    user_a = customers["a"]
    user_b = customers["b"]

    wallet_service = WalletService(db)
    wallet_a = wallet_service.get_or_create_wallet(user_a.id)
    wallet_b = wallet_service.get_or_create_wallet(user_b.id)

    # Credit User A
    wallet_service.credit(
        wallet_id=wallet_a.id,
        amount=Decimal("150.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="grant_a",
    )

    # Credit User B
    wallet_service.credit(
        wallet_id=wallet_b.id,
        amount=Decimal("300.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="grant_b",
    )
    db.commit()

    # 1. Unauthenticated request -> 401
    resp_unauth = client.get("/api/v1/market/me/wallet/history")
    assert resp_unauth.status_code == 401

    # 2. Authenticated request for User A
    secret = get_token_secret(settings)
    token_a = create_customer_session_token(
        telegram_user_id=user_a.telegram_user_id,
        user_id=user_a.id,
        secret_key=secret,
    )
    resp_a = client.get(
        "/api/v1/market/me/wallet/history",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert resp_a.status_code == 200, resp_a.text
    data_a = resp_a.json()
    assert data_a["total"] == 1
    assert len(data_a["items"]) == 1
    assert float(data_a["items"][0]["amount"]) == 150.00
    assert data_a["items"][0]["type"] == "ADMIN_CREDIT"
    assert data_a["items"][0]["label"] == "إيداع تسوية إدارية"

    # 3. Authenticated request for User B
    token_b = create_customer_session_token(
        telegram_user_id=user_b.telegram_user_id,
        user_id=user_b.id,
        secret_key=secret,
    )
    resp_b = client.get(
        "/api/v1/market/me/wallet/history",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp_b.status_code == 200, resp_b.text
    data_b = resp_b.json()
    assert data_b["total"] == 1
    assert len(data_b["items"]) == 1
    assert float(data_b["items"][0]["amount"]) == 300.00


def test_customer_wallet_history_ordering_and_signed_amounts(
    client: TestClient,
    db: Session,
    customers: dict,
    settings: Settings,
):
    """Transactions are returned newest first (wallet_sequence DESC) with properly signed amounts."""
    user_a = customers["a"]
    wallet_service = WalletService(db)
    wallet = wallet_service.get_or_create_wallet(user_a.id)

    # Tx 1: Admin Credit (+200.00)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("200.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="grant_seq_1",
    )
    # Tx 2: Store Purchase debit (-80.00)
    wallet_service.debit(
        wallet_id=wallet.id,
        amount=Decimal("80.00"),
        type="STORE_PURCHASE",
        reference_type="order",
        reference_id="order_1001",
    )
    # Tx 3: Order Refund credit (+80.00)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("80.00"),
        type="ORDER_REFUND",
        reference_type="order",
        reference_id="order_1001",
    )
    db.commit()

    secret = get_token_secret(settings)
    token = create_customer_session_token(
        telegram_user_id=user_a.telegram_user_id,
        user_id=user_a.id,
        secret_key=secret,
    )
    resp = client.get(
        "/api/v1/market/me/wallet/history",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["total"] == 3
    items = data["items"]
    assert len(items) == 3

    # Newest first: Tx 3 (ORDER_REFUND), then Tx 2 (STORE_PURCHASE), then Tx 1 (ADMIN_CREDIT)
    assert items[0]["type"] == "ORDER_REFUND"
    assert items[0]["label"] == "استرداد قيمة طلب"
    assert float(items[0]["amount"]) == 80.00

    assert items[1]["type"] == "STORE_PURCHASE"
    assert items[1]["label"] == "شراء من متجر ساب زون"
    assert float(items[1]["amount"]) == -80.00

    assert items[2]["type"] == "ADMIN_CREDIT"
    assert items[2]["label"] == "إيداع تسوية إدارية"
    assert float(items[2]["amount"]) == 200.00


def test_customer_wallet_history_pagination(
    client: TestClient,
    db: Session,
    customers: dict,
    settings: Settings,
):
    """Pagination respects page and page_size correctly."""
    user_a = customers["a"]
    wallet_service = WalletService(db)
    wallet = wallet_service.get_or_create_wallet(user_a.id)

    # Create 5 transactions
    for i in range(1, 6):
        wallet_service.credit(
            wallet_id=wallet.id,
            amount=Decimal(f"{i * 10}.00"),
            type="ADMIN_CREDIT",
            reference_type="admin",
            reference_id=f"page_test_{i}",
        )
    db.commit()

    secret = get_token_secret(settings)
    token = create_customer_session_token(
        telegram_user_id=user_a.telegram_user_id,
        user_id=user_a.id,
        secret_key=secret,
    )

    # Page 1: page_size 2
    resp1 = client.get(
        "/api/v1/market/me/wallet/history?page=1&page_size=2",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["total"] == 5
    assert data1["page"] == 1
    assert data1["page_size"] == 2
    assert data1["total_pages"] == 3
    assert len(data1["items"]) == 2
    # Newest: 50.00, 40.00
    assert float(data1["items"][0]["amount"]) == 50.00
    assert float(data1["items"][1]["amount"]) == 40.00

    # Page 2: page_size 2
    resp2 = client.get(
        "/api/v1/market/me/wallet/history?page=2&page_size=2",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["page"] == 2
    assert len(data2["items"]) == 2
    # 30.00, 20.00
    assert float(data2["items"][0]["amount"]) == 30.00
    assert float(data2["items"][1]["amount"]) == 20.00

    # Page 3: page_size 2
    resp3 = client.get(
        "/api/v1/market/me/wallet/history?page=3&page_size=2",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp3.status_code == 200
    data3 = resp3.json()
    assert data3["page"] == 3
    assert len(data3["items"]) == 1
    # 10.00
    assert float(data3["items"][0]["amount"]) == 10.00


def test_customer_wallet_endpoint_returns_total_spent(
    client: TestClient,
    db: Session,
    customers: dict,
    settings: Settings,
):
    """GET /me/wallet explicitly returns total_spent with exact server-calculated value."""
    user_a = customers["a"]
    wallet_service = WalletService(db)
    wallet = wallet_service.get_or_create_wallet(user_a.id)

    # Credit wallet with 200.00 EGP
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("200.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="credit_for_spent_test",
    )
    # Debit wallet with 75.50 EGP for a STORE_PURCHASE
    wallet_service.debit(
        wallet_id=wallet.id,
        amount=Decimal("75.50"),
        type="STORE_PURCHASE",
        reference_type="order",
        reference_id="order_spent_test",
    )
    db.commit()

    secret = get_token_secret(settings)
    token = create_customer_session_token(
        telegram_user_id=user_a.telegram_user_id,
        user_id=user_a.id,
        secret_key=secret,
    )

    resp = client.get(
        "/api/v1/market/me/wallet",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["currency"] == "EGP"
    assert Decimal(str(data["balance"])) == Decimal("124.50")
    assert Decimal(str(data["total_earned"])) == Decimal("200.00")
    assert Decimal(str(data["total_spent"])) == Decimal("75.50")
    assert Decimal(str(data["locked_balance"])) == Decimal("0.00")

