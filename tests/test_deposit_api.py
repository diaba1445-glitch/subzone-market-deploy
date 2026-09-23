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
from app.models import User, UserWallet, WalletDeposit, WalletTransaction
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.providers.payment_gateway import Sha7nawyPaymentProvider
from app.services.customer_auth import create_customer_session_token, get_token_secret


@pytest.fixture
def api_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    # Seed User A and User B
    user_a = User(
        id=101,
        telegram_user_id=111222333,
        first_name="CustomerA",
        username="cust_a",
    )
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
        balance=Decimal("0.00"),
        locked_balance=Decimal("0.00"),
        total_earned=Decimal("0.00"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    wallet_b = UserWallet(
        id=202,
        customer_id=102,
        currency="EGP",
        balance=Decimal("0.00"),
        locked_balance=Decimal("0.00"),
        total_earned=Decimal("0.00"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    session.add_all([wallet_a, wallet_b])
    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def test_client_and_auth(api_db: Session):
    def override_get_db():
        try:
            yield api_db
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


@pytest.fixture(autouse=True)
def mock_payment_gateway(monkeypatch):
    def fake_create_payment(self, **kwargs):
        return PaymentCreateResult(
            transaction_id="mock-gw-tx-1",
            reference="SH-MOCK-REF-1",
            status="pending",
            amount=kwargs["amount"],
            message="approve",
            raw={"id": 1},
        )

    def fake_get_payment_status(self, *, reference):
        return PaymentStatusResult(
            transaction_id="mock-gw-tx-1",
            reference=reference,
            status="completed",
            amount=Decimal("50.00"),
            raw={"status": True},
        )

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", fake_create_payment)
    monkeypatch.setattr(Sha7nawyPaymentProvider, "get_payment_status", fake_get_payment_status)


def test_create_deposit_success(test_client_and_auth):
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    payload = {
        "amount": 50.00,
        "wallet_method": "vf_cash",
        "wallet_number": "01012345678",
        "idempotency_key": "api-test-key-100",
    }

    res = client.post("/api/v1/market/me/wallet/deposits", json=payload, headers=headers)
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["amount"] == "50.00"
    assert data["currency"] == "EGP"
    assert data["status"] == "PENDING"
    assert data["wallet_method"] == "vf_cash"
    assert data["wallet_number_last4"] == "5678"
    assert "01012345678" not in str(data)  # Full phone is never exposed!
    assert "instruction" in data


def test_create_deposit_validation_error(test_client_and_auth):
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    # Amount < 5
    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 4.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "bad-amt-1"},
        headers=headers,
    )
    assert res.status_code == 422

    # Amount > 10,000
    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 15000.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "bad-amt-2"},
        headers=headers,
    )
    assert res.status_code == 422

    # Bad wallet method
    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "credit_card", "wallet_number": "01012345678", "idempotency_key": "bad-m-1"},
        headers=headers,
    )
    assert res.status_code == 422

    # Bad mobile number
    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01312345678", "idempotency_key": "bad-p-1"},
        headers=headers,
    )
    assert res.status_code == 422


def test_create_deposit_idempotency(test_client_and_auth):
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    payload = {
        "amount": 50.00,
        "wallet_method": "vf_cash",
        "wallet_number": "01012345678",
        "idempotency_key": "idemp-test-replay",
    }

    res1 = client.post("/api/v1/market/me/wallet/deposits", json=payload, headers=headers)
    assert res1.status_code == 201
    dep_id_1 = res1.json()["id"]

    # Replay returns identical deposit
    res2 = client.post("/api/v1/market/me/wallet/deposits", json=payload, headers=headers)
    assert res2.status_code == 201
    assert res2.json()["id"] == dep_id_1

    # Conflict with different amount
    conflict_payload = dict(payload, amount=100.00)
    res3 = client.post("/api/v1/market/me/wallet/deposits", json=conflict_payload, headers=headers)
    assert res3.status_code == 409


def test_list_and_get_isolation(test_client_and_auth):
    client, token_a, token_b = test_client_and_auth
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Customer A creates deposit
    create_res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "cust-a-dep-1"},
        headers=headers_a,
    )
    assert create_res.status_code == 201
    dep_a_id = create_res.json()["id"]

    # Customer A lists deposits
    list_a = client.get("/api/v1/market/me/wallet/deposits", headers=headers_a)
    assert list_a.status_code == 200
    assert list_a.json()["total"] == 1
    assert list_a.json()["items"][0]["id"] == dep_a_id

    # Customer B lists deposits -> empty
    list_b = client.get("/api/v1/market/me/wallet/deposits", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    # Customer A gets own deposit -> 200
    get_a = client.get(f"/api/v1/market/me/wallet/deposits/{dep_a_id}", headers=headers_a)
    assert get_a.status_code == 200
    assert get_a.json()["id"] == dep_a_id

    # Customer B gets Customer A's deposit -> 404 (Isolation)
    get_b = client.get(f"/api/v1/market/me/wallet/deposits/{dep_a_id}", headers=headers_b)
    assert get_b.status_code == 404


def test_cancel_deposit_and_isolation(test_client_and_auth):
    client, token_a, token_b = test_client_and_auth
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Customer A creates deposit
    create_res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "cancel-api-key"},
        headers=headers_a,
    )
    dep_id = create_res.json()["id"]

    # Customer B tries to cancel Customer A's deposit -> 404
    cancel_b = client.post(f"/api/v1/market/me/wallet/deposits/{dep_id}/cancel", headers=headers_b)
    assert cancel_b.status_code == 404

    # Customer A cancels own deposit -> 200, CANCELLED
    cancel_a = client.post(f"/api/v1/market/me/wallet/deposits/{dep_id}/cancel", headers=headers_a)
    assert cancel_a.status_code == 200
    assert cancel_a.json()["status"] == "CANCELLED"


def test_refresh_deposit_and_isolation(test_client_and_auth):
    client, token_a, token_b = test_client_and_auth
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    create_res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "refresh-api-key"},
        headers=headers_a,
    )
    dep_id = create_res.json()["id"]

    # Customer B tries to refresh Customer A's deposit -> 404
    ref_b = client.post(f"/api/v1/market/me/wallet/deposits/{dep_id}/refresh", headers=headers_b)
    assert ref_b.status_code == 404

    # Customer A refreshes own deposit -> 200, COMPLETED
    ref_a = client.post(f"/api/v1/market/me/wallet/deposits/{dep_id}/refresh", headers=headers_a)
    assert ref_a.status_code == 200
    assert ref_a.json()["status"] == "COMPLETED"


def test_create_deposit_without_preexisting_wallet(test_client_and_auth, api_db):
    """Regression test: User with no prior UserWallet record must succeed."""
    client, _, _ = test_client_and_auth
    user_c = User(
        id=103,
        telegram_user_id=777888999,
        first_name="CustomerC",
        username="cust_c",
    )
    api_db.add(user_c)
    api_db.commit()

    settings = get_settings()
    secret = get_token_secret(settings)
    token_c = create_customer_session_token(
        telegram_user_id=777888999,
        user_id=103,
        secret_key=secret,
        ttl_seconds=3600,
    )

    headers = {"Authorization": f"Bearer {token_c}"}
    payload = {
        "amount": 100.00,
        "wallet_method": "vf_cash",
        "wallet_number": "01003019281",
        "idempotency_key": "new-user-dep-1",
    }

    res = client.post("/api/v1/market/me/wallet/deposits", json=payload, headers=headers)
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["amount"] == "100.00"
    assert data["status"] == "PENDING"
    assert data["wallet_method"] == "vf_cash"
    assert data["wallet_number_last4"] == "9281"

    # Verify wallet was auto-created in database
    created_wallet = api_db.scalar(select(UserWallet).where(UserWallet.customer_id == 103, UserWallet.currency == "EGP"))
    assert created_wallet is not None
    assert created_wallet.status == "ACTIVE"


def test_create_deposit_provider_error_handling(test_client_and_auth, monkeypatch):
    """Test that provider errors return 502/503 and do NOT throw 500 NameError."""
    from app.providers.base import ProviderError, ProviderNotConfigured
    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    def bad_gw(*args, **kwargs):
        raise ProviderError("Gateway timeout from upstream")

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", bad_gw)
    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "gw-err-key"},
        headers=headers,
    )
    assert res.status_code == 502
    assert "Gateway timeout" in res.json()["detail"]

    def not_cfg(*args, **kwargs):
        raise ProviderNotConfigured("Payment gateway not configured")

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", not_cfg)
    res2 = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "gw-err-key-2"},
        headers=headers,
    )
    assert res2.status_code == 503
    assert "not configured" in res2.json()["detail"]


def test_create_deposit_cooldown_and_429(test_client_and_auth, monkeypatch):
    """Test 2-minute deposit cooldown, 429 response body, Retry-After header, and idempotency."""
    client, token_a, token_b = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    def fake_create(*args, **kwargs):
        return PaymentCreateResult(
            transaction_id="gw-tx-999",
            reference="SH-REF-999",
            status="pending",
            amount=kwargs["amount"],
            message="confirm",
            raw={},
        )

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", fake_create)

    # 1. Initial wallet query shows 0 cooldown
    w_res1 = client.get("/api/v1/market/me/wallet", headers=headers)
    assert w_res1.status_code == 200
    assert w_res1.json()["deposit_cooldown_remaining_seconds"] == 0

    # 2. First deposit succeeds
    res1 = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-cd-key-1"},
        headers=headers,
    )
    assert res1.status_code == 201
    d1 = res1.json()
    assert d1["cooldown_remaining_seconds"] == 120

    # 3. Wallet now reports cooldown remaining
    w_res2 = client.get("/api/v1/market/me/wallet", headers=headers)
    assert w_res2.status_code == 200
    rem = w_res2.json()["deposit_cooldown_remaining_seconds"]
    assert 115 <= rem <= 120

    # 4. Immediate second deposit with same idempotency key succeeds (replays deposit 1, NOT 429)
    res_replay = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-cd-key-1"},
        headers=headers,
    )
    assert res_replay.status_code == 201
    assert res_replay.json()["id"] == d1["id"]

    # 5. Immediate second deposit with DIFFERENT idempotency key returns 429
    res2 = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-cd-key-2"},
        headers=headers,
    )
    assert res2.status_code == 429
    body2 = res2.json()
    assert "detail" in body2
    detail = body2["detail"]
    assert detail["code"] == "DEPOSIT_COOLDOWN_ACTIVE"
    assert 1 <= detail["retry_after_seconds"] <= 120
    assert res2.headers.get("retry-after") == str(detail["retry_after_seconds"])

    # 6. Upstream Sha7nawy rate limit (ProviderRateLimitError) returns 429 instead of 502
    from app.providers.base import ProviderRateLimitError

    def rate_limited_gw(*args, **kwargs):
        raise ProviderRateLimitError("Gateway cooldown", retry_after_seconds=90)

    headers_b = {"Authorization": f"Bearer {token_b}"}
    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", rate_limited_gw)

    res_b = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-cd-key-b"},
        headers=headers_b,
    )
    assert res_b.status_code == 429
    body_b = res_b.json()["detail"]
    assert body_b["code"] == "DEPOSIT_COOLDOWN_ACTIVE"
    assert body_b["retry_after_seconds"] == 90
    assert res_b.headers.get("retry-after") == "90"


def test_multiple_deposits_without_transaction_id_store_null_and_no_unique_violation(test_client_and_auth, api_db, monkeypatch):
    """Test C (API level): Multiple deposits where transaction_id == '' store SQL NULL and do not violate unique constraint."""
    client, token_a, token_b = test_client_and_auth
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    call_count = 0

    def fake_create_empty_tx(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return PaymentCreateResult(
            transaction_id="",
            reference=f"SH-NO-TX-{call_count}",
            status="pending",
            amount=kwargs["amount"],
            message="approve",
            raw={"data": {"reference": f"SH-NO-TX-{call_count}"}},
        )

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", fake_create_empty_tx)

    # First deposit from user A
    res1 = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-notx-1"},
        headers=headers_a,
    )
    assert res1.status_code == 201, res1.text

    # Second deposit from user B (would fail with 500 Unique constraint violation if empty string was stored!)
    res2 = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 75.00, "wallet_method": "or_cash", "wallet_number": "01212345678", "idempotency_key": "api-notx-2"},
        headers=headers_b,
    )
    assert res2.status_code == 201, res2.text

    # Verify both records in database have gateway_transaction_id == None (SQL NULL)
    deposits = api_db.scalars(select(WalletDeposit).order_by(WalletDeposit.id)).all()
    assert len(deposits) == 2
    for dep in deposits:
        assert dep.gateway_transaction_id is None


def test_create_deposit_gateway_4xx_returns_502(test_client_and_auth, monkeypatch):
    """Test D (API level): Gateway 4xx returns 502 Bad Gateway with preserved details, not 500."""
    from app.providers.base import ProviderError

    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    def failing_gw(*args, **kwargs):
        raise ProviderError(
            "Payment gateway rejected request (400): Missing order_id",
            status_code=400,
            code="SH-4010",
            supplier_message="Missing order_id",
            raw={"code": "SH-4010", "message": "Missing order_id"},
        )

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", failing_gw)

    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-fail-4xx"},
        headers=headers,
    )
    assert res.status_code == 502, res.text
    detail = res.json()["detail"]
    assert "Payment gateway rejected request (400): Missing order_id" in detail
    assert "token" not in detail.lower()
    assert "key" not in detail.lower()


def test_create_deposit_gateway_5xx_returns_502(test_client_and_auth, monkeypatch):
    """Test E (API level): Gateway 5xx returns 502 Bad Gateway with preserved details, not 500."""
    from app.providers.base import ProviderError

    client, token_a, _ = test_client_and_auth
    headers = {"Authorization": f"Bearer {token_a}"}

    def failing_gw(*args, **kwargs):
        raise ProviderError(
            "Payment gateway rejected request (500): Internal gateway failure",
            status_code=500,
            code="SH-5000",
            supplier_message="Internal gateway failure",
            raw={"code": "SH-5000", "message": "Internal gateway failure"},
        )

    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", failing_gw)

    res = client.post(
        "/api/v1/market/me/wallet/deposits",
        json={"amount": 50.00, "wallet_method": "vf_cash", "wallet_number": "01012345678", "idempotency_key": "api-fail-5xx"},
        headers=headers,
    )
    assert res.status_code == 502, res.text
    detail = res.json()["detail"]
    assert "Payment gateway rejected request (500): Internal gateway failure" in detail



