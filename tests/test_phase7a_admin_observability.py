"""tests/test_phase7a_admin_observability.py

Automated tests for Phase 7A Admin Customer Wallet Observability:
  - GET /api/v1/admin/customers/{customer_id} includes wallet summary
  - GET /api/v1/admin/customers/{customer_id}/wallet returns wallet summary and up to 50 recent transactions
  - Unauthenticated access returns 401
  - Nonexistent customer returns 404
  - Customer with no prior wallet returns null or zeroed wallet gracefully
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.admin_dependencies import get_current_admin
from app.db import get_db
from app.main import app
from app.models import AdminUser, User
from app.services.wallet_service import WalletService


@pytest.fixture()
def admin_user(db: Session) -> AdminUser:
    admin = AdminUser(
        username="admin_obs",
        email="admin_obs@example.com",
        password_hash="fake_hash",
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db: Session, admin_user: AdminUser) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: admin_user
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def customer(db: Session) -> User:
    cust = User(
        id=8801,
        telegram_user_id=99887766,
        username="obs_customer",
        first_name="Observer",
    )
    db.add(cust)
    db.commit()
    db.refresh(cust)
    return cust


def test_admin_customer_detail_includes_wallet_summary(
    client: TestClient,
    db: Session,
    customer: User,
):
    """GET /api/v1/admin/customers/{id} includes accurate wallet summary."""
    wallet_service = WalletService(db)
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("250.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="grant_obs_1",
    )
    db.commit()

    resp = client.get(f"/api/v1/admin/customers/{customer.id}")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "wallet" in data
    assert data["wallet"] is not None
    assert float(data["wallet"]["balance"]) == 250.00
    assert data["wallet"]["currency"] == "EGP"
    assert data["wallet"]["status"] == "ACTIVE"
    assert float(data["wallet"]["total_earned"]) == 250.00


def test_admin_customer_wallet_detail_with_transactions(
    client: TestClient,
    db: Session,
    customer: User,
):
    """GET /api/v1/admin/customers/{id}/wallet returns full summary and up to 50 recent transactions."""
    wallet_service = WalletService(db)
    wallet = wallet_service.get_or_create_wallet(customer.id)

    # 1. Credit 500.00
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("500.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="grant_500",
    )
    # 2. Debit 120.00
    wallet_service.debit(
        wallet_id=wallet.id,
        amount=Decimal("120.00"),
        type="STORE_PURCHASE",
        reference_type="order",
        reference_id="order_999",
    )
    db.commit()

    resp = client.get(f"/api/v1/admin/customers/{customer.id}/wallet")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    wallet_summary = data["wallet"]
    assert wallet_summary is not None
    assert float(wallet_summary["balance"]) == 380.00
    assert float(wallet_summary["total_spent"]) == 120.00
    assert float(wallet_summary["total_earned"]) == 500.00

    txs = data["recent_transactions"]
    assert len(txs) == 2

    # Newest first
    assert txs[0]["wallet_sequence"] == 2
    assert txs[0]["type"] == "STORE_PURCHASE"
    assert float(txs[0]["available_delta"]) == -120.00
    assert float(txs[0]["balance_after"]) == 380.00
    assert txs[0]["reference_id"] == "order_999"

    assert txs[1]["wallet_sequence"] == 1
    assert txs[1]["type"] == "ADMIN_CREDIT"
    assert float(txs[1]["available_delta"]) == 500.00
    assert float(txs[1]["balance_after"]) == 500.00


def test_admin_customer_wallet_customer_without_wallet(
    client: TestClient,
    db: Session,
):
    """A customer with no wallet transactions returns wallet: null gracefully."""
    cust_no_wallet = User(
        id=8802,
        telegram_user_id=11223344,
        username="no_wallet_user",
        first_name="NoWallet",
    )
    db.add(cust_no_wallet)
    db.commit()

    resp = client.get(f"/api/v1/admin/customers/{cust_no_wallet.id}/wallet")
    assert resp.status_code == 200
    data = resp.json()
    assert data["wallet"] is None
    assert data["recent_transactions"] == []


def test_admin_customer_wallet_nonexistent_returns_404(
    client: TestClient,
):
    """Querying a nonexistent customer returns 404."""
    resp = client.get("/api/v1/admin/customers/99999999/wallet")
    assert resp.status_code == 404
