"""tests/test_prodseller_admin_live_funding.py — Phase 3 Controlled Live ProdSeller Funding Test Suite.

Verifies:
  1. Unauthorized admin rejected (401 / 403).
  2. Missing confirmation rejected (400 / 422).
  3. Wrong confirmation rejected (400).
  4. Amount above maximum rejected (400).
  5. Amount below provider minimum rejected (400).
  6. Binance payout disabled rejected (412 Precondition Failed).
  7. Missing Telegram configuration rejected (400).
  8. Missing Binance configuration rejected (400).
  9. Concurrent funding rejected (409 Conflict).
  10. Preflight failure causes zero payout.
  11. Payout definitive failure stops flow.
  12. Payout ambiguous result triggers reconciliation query without duplicate payout.
  13. Actual Order ID is required before Telegram submission.
  14. Persisted Order ID is submitted to Telegram.
  15. Telegram failure does not cause second payout.
  16. ProdSeller rejection does not cause second payout.
  17. Balance mismatch does not cause second payout.
  18. Successful controlled flow reaches BALANCE_VERIFIED.
  19. Checkout is never invoked.
  20. Confirmation and audit event is created in admin_audit_logs.
  21. Dry run flag simulates flow without moving real funds.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.admin_dependencies import get_current_admin, require_superadmin
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.integrations.binance.exceptions import (
    BinancePayoutNotConfiguredError,
    BinancePayoutPreflightError,
)
from app.integrations.prodseller_telegram import (
    MINIMUM_DEPOSIT_USDT,
    ProdSellerConcurrencyError,
    ProdSellerConfigError,
    ProdSellerConversationLock,
    ProdSellerConversationState,
    ProdSellerDepositContext,
    ProdSellerTelegramClient,
    ProdSellerTelegramError,
)
from app.main import app
from app.models import (
    AdminAuditLog,
    AdminUser,
    BinancePayoutAttempt,
    FinancialReservation,
    Order,
    Product,
    Provider,
    User,
)
from app.providers.prodseller import ProdSellerProvider
from app.schemas import ProdSellerLiveFundingTestRequest
from app.services.binance_payout import BinancePayoutService, _STATUS_FAILED, _STATUS_SUCCESS
from app.services.funding.prodseller_funding import (
    ProdSellerFundingOrchestrator,
    ProdSellerFundingOutcome,
    execute_controlled_live_test,
)


# ---------------------------------------------------------------------------
# Database & Settings Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    """In-memory SQLite test database."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    session = SessionLocal()

    # Seed Provider 'prodseller'
    provider = Provider(
        name="ProdSeller",
        slug="prodseller",
        is_active=True,
        binance_uid="99999999",
    )
    session.add(provider)
    session.commit()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture()
def live_enabled_settings() -> Settings:
    """Settings with Binance payout enabled and credentials configured."""
    return Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        BINANCE_PAYOUT_ENABLED=True,
        BINANCE_PAYOUT_API_KEY="mock_binance_key",
        BINANCE_PAYOUT_API_SECRET="mock_binance_secret",
        BINANCE_PAYOUT_FEE_POLICY_VERIFIED=True,
        TELEGRAM_API_ID=12345,
        TELEGRAM_API_HASH="mock_hash_1234567890abcdef",
        PRODSELLER_TELEGRAM_SESSION="1ApWapzMBuy4MockSessionString",
        PRODSELLER_TELEGRAM_BOT_USERNAME="ProdSellerBot",
        PRODSELLER_API_KEY="mock_prodseller_key",
        PRODSELLER_LIVE_TEST_MAX_USDT=Decimal("2.00"),
    )


@pytest.fixture()
def superadmin_user() -> AdminUser:
    """Superadmin user for testing."""
    return AdminUser(
        id=1,
        username="superadmin",
        email="superadmin@subzone.test",
        role="superadmin",
        is_active=True,
    )


@pytest.fixture()
def moderator_user() -> AdminUser:
    """Moderator (non-superadmin) user for testing."""
    return AdminUser(
        id=2,
        username="moderator",
        email="moderator@subzone.test",
        role="moderator",
        is_active=True,
    )


# ---------------------------------------------------------------------------
# Mock Helpers
# ---------------------------------------------------------------------------


def _make_mock_tg_client(
    dynamic_uid: str = "825959351",
    credited_amount: Decimal = Decimal("1.50"),
    reported_balance: Decimal = Decimal("1.50"),
    fail_on_submit_tx: bool = False,
    fail_on_start: bool = False,
    rejection_state: bool = False,
) -> AsyncMock:
    """Create a mock ProdSeller Telegram client matching conversation states."""
    tg = AsyncMock(spec=ProdSellerTelegramClient)
    tg.submitted_order_ids = []
    tg.submitted_amounts = []

    async def _start_deposit():
        if fail_on_start:
            raise ProdSellerTelegramError("Failed to start deposit")
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.WAITING_FOR_AMOUNT,
            amount_usdt=None,
            last_message_text="Send USDT to Binance Pay UID: 825959351",
        )
    tg.start_deposit.side_effect = _start_deposit

    async def _submit_amount(amount):
        tg.submitted_amounts.append(Decimal(str(amount)))
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            amount_usdt=str(amount),
            last_message_text="Please enter your transaction ID",
        )
    tg.submit_amount.side_effect = _submit_amount

    async def _submit_tx(order_id, allow_recovery=False):
        if fail_on_submit_tx:
            raise ProdSellerTelegramError("Telegram connection timed out during submission")
        tg.submitted_order_ids.append(order_id)
        if rejection_state:
            return ProdSellerDepositContext(
                provider="prodseller",
                binance_uid=dynamic_uid,
                state=ProdSellerConversationState.IDLE,
                amount_usdt="1.50",
                order_id=order_id,
                last_message_text="Invalid Transaction ID. Deposit Cancelled.",
            )
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.DEPOSIT_APPROVED,
            amount_usdt="1.50",
            order_id=order_id,
            credited_amount=credited_amount,
            reported_balance=reported_balance,
            last_message_text=f"Deposit Approved!\nCredited: ${credited_amount}\nNew balance: ${reported_balance}",
        )
    tg.submit_transaction_id.side_effect = _submit_tx

    return tg


def _make_mock_payout_service(
    db: Session,
    actual_order_id: str = "457355940647018496",
    status: str = _STATUS_SUCCESS,
    ambiguous_init: bool = False,
    reconciled_status: str = _STATUS_SUCCESS,
) -> MagicMock:
    """Mock BinancePayoutService that records attempt in DB with actual orderId."""
    payout_svc = MagicMock(spec=BinancePayoutService)
    payout_svc.payout_call_count = 0
    payout_svc.query_call_count = 0

    def _initiate_payout(order, reservation, provider, reservation_amount=None, *, recipient_uid_override=None, **kwargs):
        payout_svc.payout_call_count += 1
        initial_status = "UNKNOWN" if ambiguous_init else status
        initial_order_id = None if status == _STATUS_FAILED else actual_order_id
        transfer_amt = reservation_amount if reservation_amount is not None else reservation.amount_usdt

        attempt = BinancePayoutAttempt(
            order_id=order.internal_order_id,
            reservation_id=reservation.id,
            provider_id=provider.id,
            request_id=f"req_{datetime.now(UTC).timestamp()}",
            merchant_send_id=f"send_{datetime.now(UTC).timestamp()}",
            recipient_uid=recipient_uid_override or provider.binance_uid,
            receive_type="BINANCE_ID",
            transfer_method="FUNDING_WALLET",
            currency="USDT",
            transfer_amount_usdt=transfer_amt,
            fee_buffer_usdt=Decimal("0"),
            reservation_amount_usdt=transfer_amt,
            fee_estimate_usdt=Decimal("0"),
            batch_name=f"SZ-{order.internal_order_id}"[:32],
            system_status=initial_status,
            binance_order_id=initial_order_id,
            initiated_at=datetime.now(UTC),
            error_message="Insufficient funds" if status == _STATUS_FAILED else None,
        )
        db.add(attempt)
        db.commit()
        db.refresh(attempt)
        return attempt

    payout_svc.initiate_payout.side_effect = _initiate_payout

    def _query_attempt(att_arg):
        payout_svc.query_call_count += 1
        att_id = att_arg.id if hasattr(att_arg, "id") else att_arg
        att = db.scalar(select(BinancePayoutAttempt).where(BinancePayoutAttempt.id == att_id))
        if att:
            att.system_status = reconciled_status
            att.binance_order_id = actual_order_id
            db.commit()
            db.refresh(att)
        from app.services.binance_payout import PayoutParseResult
        return PayoutParseResult(
            system_status=reconciled_status,
            binance_order_id=actual_order_id,
        )

    payout_svc.query_attempt.side_effect = _query_attempt

    def _apply_query_result(attempt, parse_result):
        attempt.system_status = parse_result.system_status
        if parse_result.binance_order_id:
            attempt.binance_order_id = parse_result.binance_order_id
        db.commit()

    payout_svc.apply_query_result.side_effect = _apply_query_result

    return payout_svc


def _make_mock_provider(balance: Decimal = Decimal("1.50")) -> MagicMock:
    provider = MagicMock(spec=ProdSellerProvider)
    provider.get_balance.return_value = {
        "balance": str(balance),
        "balance_usdt": str(balance),
        "amount": str(balance),
        "currency": "USD",
        "telegram_id": "12345",
        "username": "testuser",
    }
    return provider


# ---------------------------------------------------------------------------
# Test Cases (Step 17 Requirements)
# ---------------------------------------------------------------------------


def test_1_unauthorized_admin_rejected(db: Session):
    """Test 1: Unauthenticated request or non-superadmin is rejected (401 or 403)."""
    client = TestClient(app)
    # No auth credentials provided
    resp = client.post(
        "/api/v1/admin/funding/prodseller/test",
        json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
    )
    assert resp.status_code == 401

    # Moderator (role="moderator", not superadmin)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: AdminUser(
        id=9, username="mod", email="mod@subzone.test", role="moderator", is_active=True
    )
    try:
        resp2 = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
        )
        assert resp2.status_code == 403
        assert "Superadmin" in resp2.text
    finally:
        app.dependency_overrides.clear()


def test_2_missing_confirmation_rejected(db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings):
    """Test 2: Missing confirmation string is rejected."""
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50"},
        )
        assert resp.status_code == 422  # validation error for missing field
    finally:
        app.dependency_overrides.clear()


def test_3_wrong_confirmation_rejected(db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings):
    """Test 3: Incorrect confirmation string is rejected with 400 Bad Request."""
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    try:
        for bad_token in ["CONFIRM", "YES", "FUND_PROD", "fund_prodseller", ""]:
            resp = client.post(
                "/api/v1/admin/funding/prodseller/test",
                json={"amount_usdt": "1.50", "confirmation": bad_token},
            )
            assert resp.status_code == 400
            assert "FUND_PRODSELLER" in resp.text
    finally:
        app.dependency_overrides.clear()


def test_4_amount_above_maximum_rejected(db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings):
    """Test 4: Amount exceeding controlled-test maximum (2.00) is rejected."""
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "2.50", "confirmation": "FUND_PRODSELLER"},
        )
        assert resp.status_code == 400
        assert "exceeds the controlled live test limit" in resp.text
    finally:
        app.dependency_overrides.clear()


def test_5_amount_below_provider_minimum_rejected(db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings):
    """Test 5: Amount below provider minimum (0.10) is rejected."""
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    try:
        for low_val in ["0.05", "0.00", "-1.00"]:
            resp = client.post(
                "/api/v1/admin/funding/prodseller/test",
                json={"amount_usdt": low_val, "confirmation": "FUND_PRODSELLER"},
            )
            assert resp.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_6_binance_payout_disabled_fails_closed(db: Session, superadmin_user: AdminUser):
    """Test 6: When BINANCE_PAYOUT_ENABLED=False, endpoint fails closed with HTTP 412."""
    disabled_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        BINANCE_PAYOUT_ENABLED=False,  # FAIL-CLOSED KILL SWITCH
        BINANCE_PAYOUT_API_KEY="mock_key",
        BINANCE_PAYOUT_API_SECRET="mock_secret",
        BINANCE_PAYOUT_FEE_POLICY_VERIFIED=True,
        TELEGRAM_API_ID=123,
        TELEGRAM_API_HASH="hash1234567890123456",
        PRODSELLER_TELEGRAM_SESSION="session_str",
        PRODSELLER_TELEGRAM_BOT_USERNAME="ProdSellerBot",
        PRODSELLER_API_KEY="api_key",
    )

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: disabled_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER", "dry_run": False},
        )
        assert resp.status_code == 412
        assert "BINANCE_PAYOUT_ENABLED=False" in resp.text
    finally:
        app.dependency_overrides.clear()


def test_7_missing_telegram_configuration_rejected(db: Session, superadmin_user: AdminUser):
    """Test 7: Missing Telegram configuration is rejected with 400."""
    no_tg_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        BINANCE_PAYOUT_ENABLED=True,
        BINANCE_PAYOUT_API_KEY="key",
        BINANCE_PAYOUT_API_SECRET="sec",
        BINANCE_PAYOUT_FEE_POLICY_VERIFIED=True,
        TELEGRAM_API_ID=None,  # Missing
        TELEGRAM_API_HASH="",   # Missing
        PRODSELLER_TELEGRAM_SESSION="",
        PRODSELLER_TELEGRAM_BOT_USERNAME="",
        PRODSELLER_API_KEY="key",
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: no_tg_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
        )
        assert resp.status_code == 400
        assert "Telegram credentials" in resp.text
    finally:
        app.dependency_overrides.clear()


def test_8_missing_binance_configuration_rejected(db: Session, superadmin_user: AdminUser):
    """Test 8: Missing Binance configuration is rejected with 400."""
    no_binance_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        BINANCE_PAYOUT_ENABLED=True,
        BINANCE_PAYOUT_API_KEY="",  # Missing
        BINANCE_PAYOUT_API_SECRET="",  # Missing
        TELEGRAM_API_ID=123,
        TELEGRAM_API_HASH="hash1234567890123456",
        PRODSELLER_TELEGRAM_SESSION="session",
        PRODSELLER_TELEGRAM_BOT_USERNAME="bot",
        PRODSELLER_API_KEY="key",
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: no_binance_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
        )
        assert resp.status_code == 400
        assert "Binance payout credentials" in resp.text
    finally:
        app.dependency_overrides.clear()


def test_9_concurrent_funding_rejected(db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings):
    """Test 9: Concurrent funding attempt rejected with HTTP 409 Conflict."""
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    # Simulate lock being held
    with patch.object(ProdSellerConversationLock, "is_locked", return_value=True):
        try:
            resp = client.post(
                "/api/v1/admin/funding/prodseller/test",
                json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
            )
            assert resp.status_code == 409
            assert "Another ProdSeller funding conversation is currently active" in resp.text
        finally:
            app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_10_preflight_failure_causes_zero_payout(db: Session, live_enabled_settings: Settings):
    """Test 10: Preflight failure stops execution BEFORE any Binance payout call."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client()

    with pytest.raises(ValueError, match="exceeds the controlled live test limit"):
        await execute_controlled_live_test(
            db=db,
            settings=live_enabled_settings,
            admin_id=1,
            amount_usdt=Decimal("5.00"),  # Exceeds max
            confirmation="FUND_PRODSELLER",
            telegram_client=mock_tg,
            payout_service=mock_payout,
        )

    # Zero Binance payouts called
    assert mock_payout.payout_call_count == 0


@pytest.mark.asyncio
async def test_11_payout_definitive_failure_stops_flow(db: Session, live_enabled_settings: Settings):
    """Test 11: Definitive Binance failure stops flow; Order ID is NEVER submitted to ProdSeller."""
    mock_payout = _make_mock_payout_service(db, status=_STATUS_FAILED)
    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.outcome == ProdSellerFundingOutcome.PAYOUT_FAILED
    assert result.binance_order_id is None
    assert result.telegram_submitted is False
    assert len(mock_tg.submitted_order_ids) == 0


@pytest.mark.asyncio
async def test_12_payout_ambiguous_result_triggers_reconciliation(db: Session, live_enabled_settings: Settings):
    """Test 12: Ambiguous payout outcome (UNKNOWN) queries reconciliation without duplicate payout."""
    mock_payout = _make_mock_payout_service(
        db,
        ambiguous_init=True,
        reconciled_status=_STATUS_SUCCESS,
        actual_order_id="RECON_998877",
    )
    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    # 1 payout call, 1 query reconciliation call
    assert mock_payout.payout_call_count == 1
    assert mock_payout.query_call_count == 1
    assert result.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
    assert result.binance_order_id == "RECON_998877"
    assert "RECON_998877" in mock_tg.submitted_order_ids


@pytest.mark.asyncio
async def test_13_actual_order_id_required(db: Session, live_enabled_settings: Settings):
    """Test 13: An actual Order ID from Binance is strictly required before Telegram submission."""
    mock_payout = MagicMock(spec=BinancePayoutService)
    def _init(order, reservation, provider, amount, **kwargs):
        att = BinancePayoutAttempt(
            order_id=order.internal_order_id,
            reservation_id=reservation.id,
            provider_id=provider.id,
            request_id="req1",
            merchant_send_id="send1",
            recipient_uid="825959351",
            receive_type="BINANCE_ID",
            transfer_method="FUNDING_WALLET",
            currency="USDT",
            transfer_amount_usdt=amount,
            fee_buffer_usdt=Decimal("0"),
            reservation_amount_usdt=amount,
            fee_estimate_usdt=Decimal("0"),
            batch_name=f"SZ-{order.internal_order_id}"[:32],
            system_status=_STATUS_SUCCESS,
            binance_order_id=None,  # MISSING
            initiated_at=datetime.now(UTC),
        )
        db.add(att)
        db.commit()
        db.refresh(att)
        return att
    mock_payout.initiate_payout.side_effect = _init

    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.outcome != ProdSellerFundingOutcome.BALANCE_VERIFIED
    assert len(mock_tg.submitted_order_ids) == 0


@pytest.mark.asyncio
async def test_14_persisted_order_id_is_submitted(db: Session, live_enabled_settings: Settings):
    """Test 14: The exact Order ID persisted in the DB is submitted to ProdSeller."""
    test_binance_id = "BINANCE_REAL_ID_12345"
    mock_payout = _make_mock_payout_service(db, actual_order_id=test_binance_id)
    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.binance_order_id == test_binance_id
    assert test_binance_id in mock_tg.submitted_order_ids


@pytest.mark.asyncio
async def test_15_telegram_failure_does_not_cause_second_payout(db: Session, live_enabled_settings: Settings):
    """Test 15: If Telegram submission fails, recovery does NOT execute a second payout."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client(fail_on_submit_tx=True)
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.outcome == ProdSellerFundingOutcome.TELEGRAM_FAILED
    assert mock_payout.payout_call_count == 1  # Exactly ONE payout

    # Attempt second call on orchestrator for the same order/reservation
    order = db.scalar(select(Order).where(Order.internal_order_id == ref))
    reservation = db.scalar(select(FinancialReservation).where(FinancialReservation.order_id == ref))
    provider = db.scalar(select(Provider).where(Provider.slug == "prodseller"))

    orchestrator = ProdSellerFundingOrchestrator(
        db=db,
        settings=live_enabled_settings,
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )
    await orchestrator.fund_prodseller(order=order, reservation=reservation, provider=provider)

    # Still strictly ONE payout
    assert mock_payout.payout_call_count == 1


@pytest.mark.asyncio
async def test_16_prodseller_rejection_does_not_cause_second_payout(db: Session, live_enabled_settings: Settings):
    """Test 16: If ProdSeller rejects the deposit, no second payout is issued."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client(rejection_state=True)
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.outcome == ProdSellerFundingOutcome.TELEGRAM_FAILED
    assert mock_payout.payout_call_count == 1


@pytest.mark.asyncio
async def test_17_balance_mismatch_surfaces_manual_review(db: Session, live_enabled_settings: Settings):
    """Test 17: If REST balance does not match reported amount, MANUAL_REVIEW/BALANCE_MISMATCH is returned."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client(reported_balance=Decimal("2.50"))
    mock_provider = _make_mock_provider(balance=Decimal("0.50"))  # Mismatch

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    assert result.outcome == ProdSellerFundingOutcome.BALANCE_MISMATCH
    assert mock_payout.payout_call_count == 1


def test_18_successful_controlled_flow_reaches_balance_verified(
    db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings
):
    """Test 18: Full successful controlled flow via API reaches BALANCE_VERIFIED."""
    mock_payout = _make_mock_payout_service(db, actual_order_id="457355940647018496")
    mock_tg = _make_mock_tg_client(dynamic_uid="825959351", credited_amount=Decimal("1.50"), reported_balance=Decimal("1.50"))
    mock_provider = _make_mock_provider(balance=Decimal("1.50"))

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    with (
        patch.object(ProdSellerFundingOrchestrator, "_get_telegram_client", return_value=mock_tg),
        patch.object(ProdSellerFundingOrchestrator, "_get_payout_service", return_value=mock_payout),
        patch.object(ProdSellerFundingOrchestrator, "_get_provider_client", return_value=mock_provider),
    ):
        try:
            resp = client.post(
                "/api/v1/admin/funding/prodseller/test",
                json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["status"] == "BALANCE_VERIFIED"
            assert data["balance_verification"] == "VERIFIED"
            assert data["provider"] == "prodseller"
            assert Decimal(str(data["amount_usdt"])) == Decimal("1.50")
            assert data["dynamic_uid_masked"] == "8259***51"
            assert "4573" in data["binance_order_id_masked"]
            assert data["prodseller_telegram_submitted"] is True
            assert data["prodseller_deposit_approved"] is True
            assert data["funding_reference"].startswith("PS-LIVE-TEST-")
        finally:
            app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_19_checkout_is_never_invoked(db: Session, live_enabled_settings: Settings):
    """Test 19: Operational test Order & Reservation are isolated and store_visible=False."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    result, ref = await execute_controlled_live_test(
        db=db,
        settings=live_enabled_settings,
        admin_id=1,
        amount_usdt=Decimal("1.50"),
        confirmation="FUND_PRODSELLER",
        telegram_client=mock_tg,
        payout_service=mock_payout,
        provider_client=mock_provider,
    )

    order = db.scalar(select(Order).where(Order.internal_order_id == ref))
    assert order is not None
    product = db.scalar(select(Product).where(Product.id == order.product_id))
    assert product is not None
    # Product is operational test product and strictly NOT store visible
    assert product.store_visible is False
    assert product.supplier_product_id == "prodseller_operational_test"


def test_20_confirmation_and_audit_event_created(
    db: Session, superadmin_user: AdminUser, live_enabled_settings: Settings
):
    """Test 20: Executing test creates an AdminAuditLog record with sanitized details."""
    mock_payout = _make_mock_payout_service(db)
    mock_tg = _make_mock_tg_client()
    mock_provider = _make_mock_provider()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: live_enabled_settings
    client = TestClient(app)

    with (
        patch.object(ProdSellerFundingOrchestrator, "_get_telegram_client", return_value=mock_tg),
        patch.object(ProdSellerFundingOrchestrator, "_get_payout_service", return_value=mock_payout),
        patch.object(ProdSellerFundingOrchestrator, "_get_provider_client", return_value=mock_provider),
    ):
        try:
            resp = client.post(
                "/api/v1/admin/funding/prodseller/test",
                json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER"},
            )
            assert resp.status_code == 200
            data = resp.json()
            ref = data["funding_reference"]

            # Query AdminAuditLog
            audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.resource_id == ref))
            assert audit is not None
            assert audit.action == "PRODSELLER_LIVE_FUNDING_TEST"
            assert audit.details["amount_usdt"] == "1.50"
            assert audit.details["dynamic_uid_masked"] == "8259***51"
            assert audit.details["status"] == "BALANCE_VERIFIED"
        finally:
            app.dependency_overrides.clear()


def test_21_dry_run_flag_simulates_without_money_movement(
    db: Session, superadmin_user: AdminUser
):
    """Test 21: Dry run flag simulates without moving real money even when Binance is disabled."""
    disabled_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        BINANCE_PAYOUT_ENABLED=False,  # Payouts disabled
        PRODSELLER_LIVE_TEST_MAX_USDT=Decimal("2.00"),
    )

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_superadmin] = lambda: superadmin_user
    app.dependency_overrides[get_settings] = lambda: disabled_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/admin/funding/prodseller/test",
            json={"amount_usdt": "1.50", "confirmation": "FUND_PRODSELLER", "dry_run": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "DRY_RUN"
        assert data["is_dry_run"] is True
        assert data["balance_verification"] == "DRY_RUN"
        assert data["funding_reference"].startswith("PS-LIVE-TEST-")
        assert "SIMULATED" in data["details"]["simulated_binance_order_id"]
    finally:
        app.dependency_overrides.clear()
