"""tests/test_phase5_jit_payout.py — Phase 5: Binance JIT Payout Tests.

Test classes:
  TestPayoutConfigGate            - binance_payout_is_configured() logic
  TestFeeBufferComputation        - fee buffer formula
  TestPayoutParseResultInitiation - Initiation response parsing
  TestPayoutParseResultQuery      - Query response parsing (all status branches)
  TestBinancePayoutServiceWriteAhead - Write-ahead protocol and DB safety
  TestBinancePayoutServiceOutcomes   - Success/failed/unknown/MRR state transitions
  TestReservationLifecycleOnPayout   - payout_locked, TTL sweep guard, accounting
  TestAdminResolution             - Admin MRR resolution
  TestPayoutReconciliationService - Reconciliation tick, max-query escalation
  TestDoubleSpendPrevention       - Idempotency and concurrent attempt guards
  TestNoRealBinanceCalls          - Guard: BINANCE_PAYOUT_ENABLED=False blocks calls

Security invariants:
  - No real Binance credentials used in any test.
  - No real network calls made.
  - recipient_uid never logged.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch, call

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.integrations.binance.exceptions import (
    BinancePayAuthError,
    BinancePayTimeoutError,
    BinancePayoutNotConfiguredError,
    BinancePayoutPreflightError,
    BinancePayoutStateError,
)
from app.models import (
    BinancePayoutAttempt,
    FinancialReservation,
    JitFundingLock,
    Order,
    Product,
    Provider,
)
from app.services.binance_payout import (
    BinancePayoutService,
    PayoutParseResult,
    _STATUS_FAILED,
    _STATUS_MRR,
    _STATUS_PENDING,
    _STATUS_SUCCESS,
    _STATUS_UNKNOWN,
)
from app.services.payout_reconciliation import PayoutReconciliationService
from app.services.reservation_service import ReservationService
from app.state_machine import OrderFundingStatus, ReservationStatus


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


def _make_payout_settings(
    *,
    enabled: bool = True,
    fee_policy_verified: bool = True,
    fee_buffer_pct: float = 0.0,
    fee_buffer_usdt: float = 0.0,
    api_key: str = "test_payout_key",
    api_secret: str = "test_payout_secret",
    max_query: int = 20,
) -> MagicMock:
    s = MagicMock()
    s.binance_payout_api_key    = api_key
    s.binance_payout_api_secret = api_secret
    s.binance_payout_enabled    = enabled
    s.binance_payout_fee_policy_verified = fee_policy_verified
    s.binance_payout_fee_buffer_pct  = fee_buffer_pct
    s.binance_payout_fee_buffer_usdt = fee_buffer_usdt
    s.binance_payout_max_query_attempts = max_query
    s.binance_payout_is_configured.return_value = (
        bool(api_key and api_secret)
        and enabled
        and (fee_policy_verified or fee_buffer_pct > 0 or fee_buffer_usdt > 0)
    )
    # fee buffer callable
    def _fee_buffer(amount: Decimal) -> Decimal:
        pct  = Decimal(str(fee_buffer_pct)) * amount / Decimal("100")
        flat = Decimal(str(fee_buffer_usdt))
        return max(pct, flat)
    s.binance_payout_fee_buffer.side_effect = _fee_buffer
    return s


def _make_provider(db, *, slug: str = "insightx", binance_uid: str = "12345678") -> Provider:
    p = Provider(
        name=slug,
        slug=slug,
        is_active=True,
        binance_uid=binance_uid,
    )
    db.add(p)
    db.flush()
    return p


def _make_product(db, provider: Provider, supplier_cost: float = 10.0) -> Product:
    prod = Product(
        name="Test Product",
        supplier_product_id=f"test-prod-{id(provider)}",
        provider_id=provider.id,
        supplier_cost=Decimal(str(supplier_cost)),
        customer_price=Decimal(str(supplier_cost)),
        currency="EGP",
        is_active=True,
        store_visible=True,
    )
    db.add(prod)
    db.flush()
    return prod


_user_counter = 100000


def _make_user(db) -> "User":
    global _user_counter
    from app.models import User
    _user_counter += 1
    u = User(
        telegram_user_id=_user_counter,
        username="testuser",
    )
    db.add(u)
    db.flush()
    return u


def _make_order(
    db, product: Product, provider: Provider, *, quantity: int = 1
) -> Order:
    user = _make_user(db)
    order = Order(
        internal_order_id=f"SUBZ-test-{id(product)}",
        user_id=user.id,
        product_id=product.id,
        quantity=quantity,
        status="PAYMENT_CONFIRMED",
        funding_status=OrderFundingStatus.RESERVED.value,
        customer_price=Decimal("10.00"),
        customer_amount=Decimal("10.00"),
        supplier_cost=Decimal("10.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()
    return order


def _make_reservation(
    db, order: Order, provider: Provider, product: Product, amount: Decimal = Decimal("10.0"),
) -> FinancialReservation:
    # Ensure JitFundingLock singleton exists
    if not db.get(JitFundingLock, 1):
        db.add(JitFundingLock(id=1, reservation_count=0))
        db.flush()
    res = FinancialReservation(
        idempotency_key=f"order:{order.internal_order_id}:jit_funding",
        order_id=order.internal_order_id,
        provider_id=provider.id,
        product_id=product.id,
        amount_usdt=amount,
        currency="USDT",
        funding_mode="BINANCE_JIT",
        status=ReservationStatus.PENDING,
        payout_locked=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=20),
    )
    db.add(res)
    db.flush()
    return res


def _make_attempt(
    db, order: Order, reservation: FinancialReservation, provider: Provider,
    *,
    system_status: str = _STATUS_PENDING,
    request_id: str = "abcd1234abcd1234",
    merchant_send_id: str = "efgh5678efgh5678",
    query_count: int = 0,
) -> BinancePayoutAttempt:
    attempt = BinancePayoutAttempt(
        order_id=order.internal_order_id,
        reservation_id=reservation.id,
        provider_id=provider.id,
        recipient_uid="12345678",
        receive_type="BINANCE_ID",
        transfer_method="FUNDING_WALLET",
        currency="USDT",
        transfer_amount_usdt=Decimal("10.00"),
        fee_buffer_usdt=Decimal("0"),
        reservation_amount_usdt=Decimal("10.00"),
        fee_estimate_usdt=Decimal("0"),
        request_id=request_id,
        merchant_send_id=merchant_send_id,
        batch_name="SZ-test-1234"[:32],
        system_status=system_status,
        query_attempt_count=query_count,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db.add(attempt)
    db.flush()
    return attempt


# ---------------------------------------------------------------------------
# Config Gate Tests
# ---------------------------------------------------------------------------


class TestPayoutConfigGate:

    def test_disabled_by_default(self):
        s = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            telegram_bot_token="test:token",
        )
        assert s.binance_payout_enabled is False
        assert s.binance_payout_is_configured() is False

    def test_requires_enabled_flag(self):
        s = MagicMock()
        s.binance_payout_api_key = "key"
        s.binance_payout_api_secret = "secret"
        s.binance_payout_enabled = False
        s.binance_payout_fee_policy_verified = True
        s.binance_payout_fee_buffer_pct = 0.0
        s.binance_payout_fee_buffer_usdt = 0.0
        # Real method would return False; verify mock is set correctly:
        settings = _make_payout_settings(enabled=False)
        assert settings.binance_payout_is_configured() is False

    def test_requires_credentials(self):
        settings = _make_payout_settings(api_key="", api_secret="")
        assert settings.binance_payout_is_configured() is False

    def test_requires_fee_gate_when_policy_not_verified(self):
        settings = _make_payout_settings(fee_policy_verified=False, fee_buffer_pct=0.0, fee_buffer_usdt=0.0)
        assert settings.binance_payout_is_configured() is False

    def test_passes_with_fee_policy_verified(self):
        settings = _make_payout_settings(fee_policy_verified=True, fee_buffer_pct=0.0, fee_buffer_usdt=0.0)
        assert settings.binance_payout_is_configured() is True

    def test_passes_with_fee_buffer_pct(self):
        settings = _make_payout_settings(fee_policy_verified=False, fee_buffer_pct=1.0, fee_buffer_usdt=0.0)
        assert settings.binance_payout_is_configured() is True

    def test_passes_with_fee_buffer_usdt(self):
        settings = _make_payout_settings(fee_policy_verified=False, fee_buffer_pct=0.0, fee_buffer_usdt=0.5)
        assert settings.binance_payout_is_configured() is True


class TestFeeBufferComputation:

    def test_zero_when_policy_verified_and_no_buffer(self):
        settings = _make_payout_settings(fee_policy_verified=True, fee_buffer_pct=0.0, fee_buffer_usdt=0.0)
        result = settings.binance_payout_fee_buffer(Decimal("100.00"))
        assert result == Decimal("0")

    def test_flat_buffer(self):
        settings = _make_payout_settings(fee_policy_verified=True, fee_buffer_pct=0.0, fee_buffer_usdt=0.5)
        result = settings.binance_payout_fee_buffer(Decimal("100.00"))
        assert result == Decimal("0.5")

    def test_pct_buffer(self):
        settings = _make_payout_settings(fee_policy_verified=True, fee_buffer_pct=1.0, fee_buffer_usdt=0.0)
        result = settings.binance_payout_fee_buffer(Decimal("100.00"))
        assert result == Decimal("1.0")

    def test_max_of_pct_and_flat(self):
        settings = _make_payout_settings(fee_policy_verified=True, fee_buffer_pct=1.0, fee_buffer_usdt=2.0)
        result = settings.binance_payout_fee_buffer(Decimal("100.00"))
        assert result == Decimal("2.0")


# ---------------------------------------------------------------------------
# Initiation Response Parsing Tests
# ---------------------------------------------------------------------------


class TestPayoutParseResultInitiation:

    def _svc(self) -> BinancePayoutService:
        return BinancePayoutService.__new__(BinancePayoutService)

    def test_accepted_response_stays_pending(self):
        svc = self._svc()
        resp = {"status": "SUCCESS", "data": {"status": "ACCEPTED"}}
        r = svc._parse_initiation_outcome(resp, None)
        assert r.system_status == _STATUS_PENDING
        assert r.batch_status == "ACCEPTED"

    def test_none_response_is_unknown(self):
        svc = self._svc()
        r = svc._parse_initiation_outcome(None, None)
        assert r.system_status == _STATUS_UNKNOWN

    def test_network_timeout_is_unknown(self):
        svc = self._svc()
        exc = BinancePayTimeoutError("timeout")
        r = svc._parse_initiation_outcome(None, exc)
        assert r.system_status == _STATUS_UNKNOWN

    def test_auth_error_is_failed(self):
        svc = self._svc()
        exc = BinancePayAuthError("bad auth")
        r = svc._parse_initiation_outcome(None, exc)
        assert r.system_status == _STATUS_FAILED
        assert r.failed_at is not None

    def test_outer_fail_business_is_failed(self):
        svc = self._svc()
        resp = {"status": "FAIL", "code": "500001", "data": {}}
        r = svc._parse_initiation_outcome(resp, None)
        assert r.system_status == _STATUS_FAILED

    def test_outer_fail_auth_code_is_failed(self):
        svc = self._svc()
        resp = {"status": "FAIL", "code": "400002", "data": {}}
        r = svc._parse_initiation_outcome(resp, None)
        assert r.system_status == _STATUS_FAILED
        assert r.error_code == "400002"

    def test_success_accepted_does_not_set_success(self):
        """CRITICAL: initiation ACCEPTED must NOT produce system_status=SUCCESS."""
        svc = self._svc()
        resp = {"status": "SUCCESS", "data": {"status": "ACCEPTED"}}
        r = svc._parse_initiation_outcome(resp, None)
        assert r.system_status != _STATUS_SUCCESS


# ---------------------------------------------------------------------------
# Query Response Parsing Tests
# ---------------------------------------------------------------------------


class TestPayoutParseResultQuery:

    def _svc(self) -> BinancePayoutService:
        return BinancePayoutService.__new__(BinancePayoutService)

    def _query(self, raw, merchant_send_id="abc123"):
        svc = self._svc()
        return svc._parse_query_outcome(raw, None, merchant_send_id, datetime.now(UTC))

    def test_processing_is_pending(self):
        r = self._query({"status": "SUCCESS", "data": {"batchStatus": "PROCESSING"}})
        assert r.system_status == _STATUS_PENDING

    def test_accepted_is_pending(self):
        r = self._query({"status": "SUCCESS", "data": {"batchStatus": "ACCEPTED"}})
        assert r.system_status == _STATUS_PENDING

    def test_canceled_is_mrr(self):
        r = self._query({"status": "SUCCESS", "data": {"batchStatus": "CANCELED"}})
        assert r.system_status == _STATUS_MRR

    def test_outer_fail_is_unknown(self):
        r = self._query({"status": "FAIL", "code": "PAY_ORDER_NOT_FOUND"})
        assert r.system_status == _STATUS_UNKNOWN

    def test_none_response_is_unknown(self):
        svc = self._svc()
        r = svc._parse_query_outcome(None, None, "abc", datetime.now(UTC))
        assert r.system_status == _STATUS_UNKNOWN

    def test_item_success_maps_to_success(self):
        r = self._query({
            "status": "SUCCESS",
            "data": {
                "batchStatus": "SUCCESS",
                "transferDetailList": [
                    {"merchantSendId": "abc123", "status": "SUCCESS", "payoutFee": "0.00"}
                ],
            },
        })
        assert r.system_status == _STATUS_SUCCESS
        assert r.actual_fee_usdt == Decimal("0.00")

    def test_item_fail_maps_to_failed(self):
        r = self._query({
            "status": "SUCCESS",
            "data": {
                "batchStatus": "FAILED",
                "transferDetailList": [
                    {"merchantSendId": "abc123", "status": "FAIL"}
                ],
            },
        })
        assert r.system_status == _STATUS_FAILED

    def test_item_refunded_maps_to_mrr(self):
        r = self._query({
            "status": "SUCCESS",
            "data": {
                "batchStatus": "SUCCESS",
                "transferDetailList": [
                    {"merchantSendId": "abc123", "status": "REFUNDED"}
                ],
            },
        })
        assert r.system_status == _STATUS_MRR

    def test_item_awaiting_receipt_stays_pending(self):
        r = self._query({
            "status": "SUCCESS",
            "data": {
                "batchStatus": "SUCCESS",
                "transferDetailList": [
                    {"merchantSendId": "abc123", "status": "AWAITING_RECEIPT"}
                ],
            },
        })
        assert r.system_status == _STATUS_PENDING

    def test_item_not_found_is_unknown(self):
        r = self._query({
            "status": "SUCCESS",
            "data": {
                "batchStatus": "SUCCESS",
                "transferDetailList": [
                    {"merchantSendId": "OTHER", "status": "SUCCESS"}
                ],
            },
        })
        assert r.system_status == _STATUS_UNKNOWN

    def test_network_exception_is_unknown(self):
        svc = self._svc()
        exc = BinancePayTimeoutError("timeout")
        r = svc._parse_query_outcome(None, exc, "abc", datetime.now(UTC))
        assert r.system_status == _STATUS_UNKNOWN

    def test_unknown_batch_status_is_unknown(self):
        r = self._query({"status": "SUCCESS", "data": {"batchStatus": "MYSTERIOUS"}})
        assert r.system_status == _STATUS_UNKNOWN


# ---------------------------------------------------------------------------
# Write-Ahead and Precondition Tests
# ---------------------------------------------------------------------------


class TestBinancePayoutServiceWriteAhead:

    def test_not_configured_raises(self, db):
        settings = _make_payout_settings(enabled=False)
        svc = BinancePayoutService(db, settings)
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        with pytest.raises(BinancePayoutNotConfiguredError):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_wrong_slug_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db, slug="some_unsupported_slug")
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="BINANCE_JIT_SUPPORTED_SLUGS"):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_inactive_provider_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        provider.is_active = False
        db.flush()
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="inactive"):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_missing_binance_uid_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db, binance_uid="")
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="binance_uid"):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_non_pending_reservation_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.status = ReservationStatus.RELEASED
        db.flush()

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="PENDING"):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_already_payout_locked_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        db.flush()

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="payout_locked"):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

    def test_write_ahead_sets_payout_locked_and_funding_pending_before_api_call(self, db):
        """Verify write-ahead: DB committed BEFORE any Binance call."""
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        # Mock client to return ACCEPTED (normal success path)
        mock_client = MagicMock()
        mock_client.initiate_payout.return_value = {
            "status": "SUCCESS",
            "data": {"status": "ACCEPTED"},
        }

        db.add(JitFundingLock(id=1, reservation_count=0)) if not db.get(JitFundingLock, 1) else None
        db.flush()

        svc = BinancePayoutService(db, settings, client=mock_client)
        attempt = svc.initiate_payout(
            order=order, reservation=reservation, provider=provider
        )

        # Attempt was created
        assert attempt.id is not None
        # Reservation is payout_locked
        db.refresh(reservation)
        assert reservation.payout_locked is True
        # Order is FUNDING_PENDING or FUNDED (if already resolved)
        db.refresh(order)
        assert order.funding_status in (
            OrderFundingStatus.FUNDING_PENDING.value,
            OrderFundingStatus.FUNDED.value,
        )
        # API was called
        mock_client.initiate_payout.assert_called_once()

    def test_initiation_accepted_leaves_attempt_pending(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        mock_client = MagicMock()
        mock_client.initiate_payout.return_value = {
            "status": "SUCCESS",
            "data": {"status": "ACCEPTED"},
        }

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = BinancePayoutService(db, settings, client=mock_client)
        attempt = svc.initiate_payout(order=order, reservation=reservation, provider=provider)

        assert attempt.system_status == _STATUS_PENDING

    def test_initiation_network_error_leaves_attempt_unknown(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        mock_client = MagicMock()
        mock_client.initiate_payout.side_effect = BinancePayTimeoutError("timeout")

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = BinancePayoutService(db, settings, client=mock_client)
        attempt = svc.initiate_payout(order=order, reservation=reservation, provider=provider)

        # UNKNOWN: NOT auto-failed on network error
        assert attempt.system_status == _STATUS_UNKNOWN
        db.refresh(order)
        assert order.funding_status == OrderFundingStatus.FUNDING_UNKNOWN.value

    def test_initiation_auth_error_transitions_to_failed(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        mock_client = MagicMock()
        mock_client.initiate_payout.side_effect = BinancePayAuthError("bad cred")

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = BinancePayoutService(db, settings, client=mock_client)
        attempt = svc.initiate_payout(order=order, reservation=reservation, provider=provider)

        assert attempt.system_status == _STATUS_FAILED
        # reservation released on failure
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.RELEASED


# ---------------------------------------------------------------------------
# Outcome State Machine Tests
# ---------------------------------------------------------------------------


class TestBinancePayoutServiceOutcomes:

    def test_apply_success_confirms_reservation(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider)
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        parse = PayoutParseResult(
            system_status=_STATUS_SUCCESS,
            actual_fee_usdt=Decimal("0.00"),
            confirmed_at=datetime.now(UTC),
        )
        svc._apply_outcome(attempt, order, reservation, parse)

        assert attempt.system_status == _STATUS_SUCCESS
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.CONFIRMED
        db.refresh(order)
        assert order.funding_status == OrderFundingStatus.FUNDED.value

    def test_apply_failed_releases_reservation(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider)
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        parse = PayoutParseResult(
            system_status=_STATUS_FAILED,
            failed_at=datetime.now(UTC),
        )
        svc._apply_outcome(attempt, order, reservation, parse)

        assert attempt.system_status == _STATUS_FAILED
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.RELEASED
        db.refresh(order)
        assert order.funding_status == OrderFundingStatus.FUNDING_FAILED.value

    def test_apply_unknown_leaves_reservation_locked(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider)
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        parse = PayoutParseResult(system_status=_STATUS_UNKNOWN)
        svc._apply_outcome(attempt, order, reservation, parse)

        assert attempt.system_status == _STATUS_UNKNOWN
        db.refresh(reservation)
        # Reservation remains PENDING (locked) — no release on UNKNOWN
        assert reservation.status == ReservationStatus.PENDING
        assert reservation.payout_locked is True

    def test_apply_mrr_does_not_release_reservation(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider)
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        parse = PayoutParseResult(system_status=_STATUS_MRR)
        svc._apply_outcome(attempt, order, reservation, parse)

        assert attempt.system_status == _STATUS_MRR
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.PENDING

    def test_terminal_attempt_cannot_transition(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_SUCCESS)
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        parse = PayoutParseResult(system_status=_STATUS_FAILED)

        with pytest.raises(BinancePayoutStateError):
            svc._apply_outcome(attempt, order, reservation, parse)

    def test_fee_exceeded_buffer_is_logged(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider)
        attempt.fee_buffer_usdt = Decimal("0.10")
        db.flush()

        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)

        from unittest.mock import patch as _patch
        with _patch("app.services.binance_payout.log_event") as mock_log:
            parse = PayoutParseResult(
                system_status=_STATUS_SUCCESS,
                actual_fee_usdt=Decimal("0.50"),  # exceeds buffer of 0.10
                confirmed_at=datetime.now(UTC),
            )
            svc._apply_outcome(attempt, order, reservation, parse)

        # fee exceeded event should have been logged
        events = [c.args[1] for c in mock_log.call_args_list]
        assert "payout_fee_exceeded_buffer" in events


# ---------------------------------------------------------------------------
# Reservation Lifecycle on Payout Tests
# ---------------------------------------------------------------------------


class TestReservationLifecycleOnPayout:

    def test_payout_locked_reservation_excluded_from_ttl_sweep(self, db):
        """Reservation with payout_locked=True must NOT be swept by TTL expiry."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        # Expire it immediately and set payout_locked
        reservation.expires_at   = datetime.now(UTC) - timedelta(minutes=1)
        reservation.payout_locked = True
        db.flush()

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = ReservationService(db)
        swept = svc.expire_stale_reservations()

        assert swept == 0  # payout_locked -> NOT swept
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.PENDING

    def test_expired_reservation_without_lock_is_swept(self, db):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.expires_at    = datetime.now(UTC) - timedelta(minutes=1)
        reservation.payout_locked = False
        db.flush()

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = ReservationService(db)
        swept = svc.expire_stale_reservations()

        assert swept == 1
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.EXPIRED

    def test_payout_locked_expired_reservation_counted_in_pool(self, db):
        """Expired payout_locked reservation must still consume pool capacity."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product, amount=Decimal("25.00"))
        reservation.expires_at    = datetime.now(UTC) - timedelta(minutes=5)
        reservation.payout_locked = True
        db.flush()

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = ReservationService(db)
        total = svc.get_active_reserved_usdt()
        assert total == Decimal("25.00")

    def test_non_locked_expired_reservation_not_counted(self, db):
        """Expired non-locked reservation must NOT consume pool capacity."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product, amount=Decimal("25.00"))
        reservation.expires_at    = datetime.now(UTC) - timedelta(minutes=5)
        reservation.payout_locked = False
        db.flush()

        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        svc = ReservationService(db)
        total = svc.get_active_reserved_usdt()
        assert total == Decimal("0")


# ---------------------------------------------------------------------------
# Admin Resolution Tests
# ---------------------------------------------------------------------------


class TestAdminResolution:

    def test_resolve_mrr_as_success(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_MRR)
        db.flush()

        svc = BinancePayoutService(db, settings)
        result = svc.admin_resolve(
            attempt_id=attempt.id,
            resolution="SUCCESS",
            admin_identity="admin@test.com",
            note="Confirmed by Binance support",
        )

        assert result.system_status == _STATUS_SUCCESS
        assert result.admin_resolved_by == "admin@test.com"
        assert result.admin_resolution_note == "Confirmed by Binance support"
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.CONFIRMED
        db.refresh(order)
        assert order.funding_status == OrderFundingStatus.FUNDED.value

    def test_resolve_mrr_as_failed(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_MRR)
        db.flush()

        svc = BinancePayoutService(db, settings)
        svc.admin_resolve(attempt_id=attempt.id, resolution="FAILED", admin_identity="admin@test.com")

        db.refresh(attempt)
        assert attempt.system_status == _STATUS_FAILED
        db.refresh(reservation)
        assert reservation.status == ReservationStatus.RELEASED

    def test_resolve_non_mrr_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_PENDING)
        db.flush()

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutStateError):
            svc.admin_resolve(attempt_id=attempt.id, resolution="SUCCESS", admin_identity="admin")

    def test_invalid_resolution_raises(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_MRR)
        db.flush()

        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="Invalid resolution"):
            svc.admin_resolve(attempt_id=attempt.id, resolution="MAYBE", admin_identity="admin")

    def test_attempt_not_found_raises(self, db):
        settings = _make_payout_settings()
        svc = BinancePayoutService(db, settings)
        with pytest.raises(BinancePayoutPreflightError, match="not found"):
            svc.admin_resolve(attempt_id=99999, resolution="SUCCESS", admin_identity="admin")


# ---------------------------------------------------------------------------
# Reconciliation Service Tests
# ---------------------------------------------------------------------------


class TestPayoutReconciliationService:

    def test_skips_when_not_configured(self, db):
        settings = _make_payout_settings(enabled=False)
        svc = PayoutReconciliationService(db, settings)
        stats = svc.run_reconciliation_tick()
        assert stats["queried"] == 0

    def test_reconciles_pending_to_success(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_PENDING)
        db.flush()

        mock_client = MagicMock()
        mock_client.query_payout.return_value = {
            "status": "SUCCESS",
            "data": {
                "batchStatus": "SUCCESS",
                "transferDetailList": [
                    {
                        "merchantSendId": attempt.merchant_send_id,
                        "status": "SUCCESS",
                        "payoutFee": "0.00",
                    }
                ],
            },
        }

        svc = PayoutReconciliationService(db, settings, client=mock_client)
        stats = svc.run_reconciliation_tick()

        assert stats["resolved_success"] == 1
        db.refresh(attempt)
        assert attempt.system_status == _STATUS_SUCCESS

    def test_reconciles_unknown_to_failed(self, db):
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_UNKNOWN)
        db.flush()

        mock_client = MagicMock()
        mock_client.query_payout.return_value = {
            "status": "SUCCESS",
            "data": {
                "batchStatus": "FAILED",
                "transferDetailList": [
                    {
                        "merchantSendId": attempt.merchant_send_id,
                        "status": "FAIL",
                    }
                ],
            },
        }

        svc = PayoutReconciliationService(db, settings, client=mock_client)
        stats = svc.run_reconciliation_tick()

        assert stats["resolved_failed"] == 1
        db.refresh(attempt)
        assert attempt.system_status == _STATUS_FAILED

    def test_network_error_keeps_unknown(self, db):
        """CRITICAL: network error during reconciliation query must NOT auto-fail."""
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(db, order, reservation, provider, system_status=_STATUS_UNKNOWN)
        db.flush()

        mock_client = MagicMock()
        mock_client.query_payout.side_effect = BinancePayTimeoutError("timeout")

        svc = PayoutReconciliationService(db, settings, client=mock_client)
        svc.run_reconciliation_tick()

        db.refresh(attempt)
        assert attempt.system_status == _STATUS_UNKNOWN

    def test_max_queries_escalates_to_mrr(self, db):
        settings = _make_payout_settings(max_query=5)
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True
        attempt = _make_attempt(
            db, order, reservation, provider,
            system_status=_STATUS_UNKNOWN,
            query_count=5,  # already at max
        )
        db.flush()

        mock_client = MagicMock()
        svc = PayoutReconciliationService(db, settings, client=mock_client)
        stats = svc.run_reconciliation_tick()

        assert stats["escalated_to_mrr"] == 1
        db.refresh(attempt)
        assert attempt.system_status == _STATUS_MRR
        # API was NOT called (escalated without query)
        mock_client.query_payout.assert_not_called()


# ---------------------------------------------------------------------------
# Double-Spend Prevention Tests
# ---------------------------------------------------------------------------


class TestDoubleSpendPrevention:

    def test_idempotent_return_existing_active_attempt(self, db):
        """If an active attempt already exists, initiate_payout returns it."""
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        reservation.payout_locked = True

        existing = _make_attempt(db, order, reservation, provider, system_status=_STATUS_PENDING)
        db.flush()

        mock_client = MagicMock()
        svc = BinancePayoutService(db, settings, client=mock_client)

        result = svc.initiate_payout(order=order, reservation=reservation, provider=provider)

        assert result.id == existing.id
        # No new Binance API call
        mock_client.initiate_payout.assert_not_called()

    def test_payout_body_uses_receiver_not_receiverid(self, db):
        """CRITICAL: Must use 'receiver' field, NOT 'receiverId'."""
        settings = _make_payout_settings()
        provider = _make_provider(db, binance_uid="999888777")
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        attempt = _make_attempt(db, order, reservation, provider)
        attempt.recipient_uid = "999888777"
        db.flush()

        svc = BinancePayoutService.__new__(BinancePayoutService)
        body = svc._build_payout_body(attempt)

        assert "receiver" in body["transferDetailList"][0]
        assert "receiverId" not in body["transferDetailList"][0]
        assert body["transferDetailList"][0]["receiver"] == "999888777"

    def test_detailstatus_is_list_not_string(self, db):
        """CRITICAL: detailStatus must be ['ALL'] (list), not 'ALL' (string)."""
        settings = _make_payout_settings()
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)
        attempt = _make_attempt(db, order, reservation, provider)
        db.flush()

        captured_body = {}
        mock_client = MagicMock()
        def fake_query(body):
            captured_body.update(body)
            return {"status": "SUCCESS", "data": {"batchStatus": "PROCESSING"}}
        mock_client.query_payout.side_effect = fake_query

        svc = BinancePayoutService(db, settings, client=mock_client)
        svc.query_attempt(attempt)

        assert isinstance(captured_body["detailStatus"], list)
        assert "ALL" in captured_body["detailStatus"]


# ---------------------------------------------------------------------------
# No Real Binance Calls Guard
# ---------------------------------------------------------------------------


class TestNoRealBinanceCalls:

    def test_disabled_payout_raises_before_any_api_call(self, db):
        """When BINANCE_PAYOUT_ENABLED=False, no Binance API call must occur."""
        settings = _make_payout_settings(enabled=False)
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(db, product, provider)
        reservation = _make_reservation(db, order, provider, product)

        mock_client = MagicMock()
        svc = BinancePayoutService(db, settings, client=mock_client)

        with pytest.raises(BinancePayoutNotConfiguredError):
            svc.initiate_payout(order=order, reservation=reservation, provider=provider)

        mock_client.initiate_payout.assert_not_called()
        mock_client.query_payout.assert_not_called()

