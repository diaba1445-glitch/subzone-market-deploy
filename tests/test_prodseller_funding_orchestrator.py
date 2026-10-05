"""tests/test_prodseller_funding_orchestrator.py — Tests for Phase 2 ProdSeller Funding Bridge.

Validates the complete safe handoff:
  - ProdSeller Telegram dynamic UID extraction
  - Amount validation
  - Waiting for transaction ID prompt
  - Actual Binance payout initiation & orderId capture
  - DB persistence BEFORE Telegram submission
  - Safe Order ID submission to ProdSeller
  - Detection of "Deposit Approved!"
  - Independent REST balance verification
  - Crash recovery & idempotency (NEVER double payout)
  - Dry run mode
  - ZERO money movement in tests
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.integrations.prodseller_telegram import (
    MINIMUM_DEPOSIT_USDT,
    ProdSellerConversationLock,
    ProdSellerConversationState,
    ProdSellerDepositContext,
    ProdSellerTelegramClient,
    ProdSellerTelegramError,
    extract_credited_amount,
    extract_reported_balance,
    is_deposit_approved,
    is_verifying_message,
)
from app.models import (
    BinancePayoutAttempt,
    FinancialReservation,
    Order,
    Product,
    Provider,
    User,
)
from app.providers.prodseller import ProdSellerProvider
from app.services.binance_payout import BinancePayoutService, _STATUS_FAILED, _STATUS_SUCCESS
from app.services.funding.prodseller_funding import (
    ProdSellerFundingOrchestrator,
    ProdSellerFundingOutcome,
    ProdSellerFundingResult,
)


@pytest.fixture()
def db():
    """Isolated SQLite in-memory test database."""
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


@pytest.fixture()
def test_data(db):
    """Seed provider, user, product, order, reservation."""
    user = User(telegram_user_id=12345678, username="testbuyer")
    db.add(user)

    provider = Provider(
        name="ProdSeller",
        slug="prodseller",
        is_active=True,
        binance_uid="99999999",  # Static provider default (should be overridden by dynamic UID)
    )
    db.add(provider)
    db.flush()

    product = Product(
        name="ChatGPT Plus 1 Month",
        supplier_product_id="prod_chatgpt_1m",
        provider_id=provider.id,
        supplier_cost=Decimal("1.5000"),
        customer_price=Decimal("1.8000"),
        currency="EGP",
        is_active=True,
        store_visible=True,
    )
    db.add(product)
    db.flush()

    order = Order(
        internal_order_id="SUBZ-2026-TEST-001",
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        status="PAYMENT_CONFIRMED",
        customer_price=Decimal("1.80"),
        customer_amount=Decimal("1.80"),
        supplier_cost=Decimal("1.50"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    from datetime import timedelta
    reservation = FinancialReservation(
        idempotency_key=f"order:{order.internal_order_id}:jit_funding",
        order_id=order.internal_order_id,
        provider_id=provider.id,
        product_id=product.id,
        amount_usdt=Decimal("1.5000"),
        currency="USDT",
        funding_mode="BINANCE_JIT",
        status="CONFIRMED",
        payout_locked=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=20),
    )
    db.add(reservation)
    db.flush()

    return {
        "user": user,
        "provider": provider,
        "product": product,
        "order": order,
        "reservation": reservation,
    }


def _make_mock_tg_client(
    dynamic_uid: str = "825959351",
    credited_amount: Decimal = Decimal("1.50"),
    reported_balance: Decimal = Decimal("1.50"),
    fail_on_submit_tx: bool = False,
    fail_on_amount: bool = False,
) -> AsyncMock:
    """Create a mock ProdSeller Telegram client matching conversation states."""
    tg = AsyncMock(spec=ProdSellerTelegramClient)
    tg.submitted_order_ids = []
    tg.submitted_amounts = []

    # start_deposit returns WAITING_FOR_AMOUNT with dynamic UID
    async def _start_deposit():
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.WAITING_FOR_AMOUNT,
            amount_usdt=None,
            last_message_text="Send USDT to Binance Pay UID: 825959351\nThen send me the Order ID.",
        )
    tg.start_deposit.side_effect = _start_deposit

    # submit_amount returns WAITING_FOR_TRANSACTION_ID
    async def _submit_amount(amount):
        if fail_on_amount:
            raise ProdSellerTelegramError("Amount rejected by bot")
        tg.submitted_amounts.append(Decimal(str(amount)))
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            amount_usdt=str(amount),
            last_message_text="Please enter your transaction ID (TxHash / Order ID / Reference number)",
        )
    tg.submit_amount.side_effect = _submit_amount

    # submit_transaction_id returns DEPOSIT_APPROVED
    async def _submit_tx(order_id, allow_recovery=False):
        if fail_on_submit_tx:
            raise ProdSellerTelegramError("Telegram connection timed out during submission")
        tg.submitted_order_ids.append(order_id)
        return ProdSellerDepositContext(
            provider="prodseller",
            binance_uid=dynamic_uid,
            state=ProdSellerConversationState.DEPOSIT_APPROVED,
            amount_usdt="1.50",
            order_id=order_id,
            credited_amount=credited_amount,
            reported_balance=reported_balance,
            last_message_text=(
                f"Deposit Approved!\nCredited: ${credited_amount}\nNew balance: ${reported_balance}"
            ),
        )
    tg.submit_transaction_id.side_effect = _submit_tx

    return tg


def _make_mock_payout_service(
    db,
    actual_order_id: str = "457355940647018496",
    status: str = _STATUS_SUCCESS,
) -> MagicMock:
    """Mock BinancePayoutService that records attempt in DB with actual orderId."""
    payout_svc = MagicMock(spec=BinancePayoutService)

    def _initiate_payout(order, reservation, provider, reservation_amount=None, *, recipient_uid_override=None, **kwargs):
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
            system_status=status,
            binance_order_id=actual_order_id if status == _STATUS_SUCCESS else None,
            initiated_at=datetime.now(UTC),
        )
        db.add(attempt)
        db.commit()
        db.refresh(attempt)
        return attempt

    payout_svc.initiate_payout.side_effect = _initiate_payout
    return payout_svc


def _make_mock_provider(balance_usdt: Decimal = Decimal("1.50")) -> MagicMock:
    """Mock ProdSellerProvider for REST API balance checks."""
    provider = MagicMock(spec=ProdSellerProvider)
    provider.get_balance.return_value = {
        "balance": str(balance_usdt),
        "balance_usdt": str(balance_usdt),
        "amount": str(balance_usdt),
        "currency": "USDT",
        "telegram_id": "12345",
        "username": "testuser",
    }
    return provider


# ===========================================================================
# PHASE 2 TESTS
# ===========================================================================


class TestProdSellerMessageParsing:
    """Tests for regex message detection and decimal extraction."""

    def test_verifying_message_detection(self):
        msg = "Verifying your payment on Binance... please wait."
        assert is_verifying_message(msg) is True
        assert is_verifying_message("Payment received") is False

    def test_deposit_approved_detection(self):
        msg = "Deposit Approved!\nCredited: $1.50\nNew balance: $1.50"
        assert is_deposit_approved(msg) is True
        assert is_deposit_approved("Deposit Rejected") is False

    def test_extract_credited_and_reported_balance_decimals(self):
        msg = "Deposit Approved!\nCredited: $1.5000\nNew balance: $2.75"
        credited = extract_credited_amount(msg)
        bal = extract_reported_balance(msg)
        assert credited == Decimal("1.5000")
        assert bal == Decimal("2.75")
        assert isinstance(credited, Decimal)
        assert isinstance(bal, Decimal)

    def test_unknown_message_not_treated_as_approved(self):
        msg = "Unexpected error from Binance: invalid order"
        assert is_deposit_approved(msg) is False
        assert is_verifying_message(msg) is False
        assert extract_credited_amount(msg) is None


@pytest.mark.asyncio
class TestProdSellerFundingOrchestrator:
    """Core orchestration tests."""

    async def test_successful_end_to_end_funding(self, db, test_data):
        """1. Successful Binance payout extracts orderId, persists it, submits to ProdSeller,
        approves on Telegram, and verifies balance via REST."""
        settings = Settings()
        tg_mock = _make_mock_tg_client(dynamic_uid="825959351", credited_amount=Decimal("1.50"), reported_balance=Decimal("1.50"))
        payout_mock = _make_mock_payout_service(db, actual_order_id="457355940647018496")
        provider_mock = _make_mock_provider(balance_usdt=Decimal("1.50"))

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        assert res.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert res.is_fully_successful is True
        assert res.binance_order_id == "457355940647018496"
        assert res.dynamic_uid == "825959351"
        assert res.telegram_submitted is True
        assert res.telegram_approved is True
        assert res.credited_amount == Decimal("1.50")
        assert res.reported_balance == Decimal("1.50")
        assert res.rest_verified_balance == Decimal("1.50")

        # Verify DB attempt state
        attempt = db.scalar(
            select(BinancePayoutAttempt).where(
                BinancePayoutAttempt.order_id == test_data["order"].internal_order_id
            )
        )
        assert attempt is not None
        assert attempt.binance_order_id == "457355940647018496"
        assert attempt.prodseller_order_id_submitted is True
        assert attempt.prodseller_order_id_submitted_at is not None
        assert attempt.prodseller_deposit_approved is True
        assert attempt.prodseller_deposit_approved_at is not None
        assert attempt.prodseller_credited_amount == Decimal("1.50")
        assert attempt.prodseller_reported_balance == Decimal("1.50")
        assert attempt.prodseller_rest_verified_balance == Decimal("1.50")
        assert attempt.prodseller_balance_verified_at is not None

        # Verify dynamic UID was used for payout instead of static provider UID
        assert attempt.recipient_uid == "825959351"
        assert attempt.recipient_uid != test_data["provider"].binance_uid

        # Verify correct Order ID reached ProdSeller
        assert tg_mock.submitted_order_ids == ["457355940647018496"]
        assert tg_mock.submitted_amounts == [Decimal("1.50")]

    async def test_order_id_persisted_before_telegram_submission(self, db, test_data):
        """2 & 3 & 4. Order ID is committed to DB BEFORE any Telegram submission call."""
        settings = Settings()
        persisted_before_send = False

        tg_mock = _make_mock_tg_client()
        original_submit_tx = tg_mock.submit_transaction_id.side_effect

        async def _check_db_before_submitting(order_id, **kwargs):
            nonlocal persisted_before_send
            # Query DB right now: is binance_order_id already stored and committed?
            row = db.scalar(
                select(BinancePayoutAttempt).where(
                    BinancePayoutAttempt.order_id == test_data["order"].internal_order_id
                )
            )
            if row and row.binance_order_id == order_id:
                persisted_before_send = True
            return await original_submit_tx(order_id, **kwargs)

        tg_mock.submit_transaction_id.side_effect = _check_db_before_submitting
        payout_mock = _make_mock_payout_service(db, actual_order_id="998877665544332211")
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        assert res.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert persisted_before_send is True

    async def test_rest_balance_mismatch_produces_non_success_state(self, db, test_data):
        """7 & 8. Telegram approved, but REST balance reports 0.00 -> BALANCE_MISMATCH."""
        settings = Settings()
        tg_mock = _make_mock_tg_client(credited_amount=Decimal("1.50"), reported_balance=Decimal("1.50"))
        payout_mock = _make_mock_payout_service(db)
        # REST balance reports 0.00
        provider_mock = _make_mock_provider(balance_usdt=Decimal("0.00"))

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
            max_balance_retries=1,
            balance_retry_delay=0.01,
        )

        assert res.outcome == ProdSellerFundingOutcome.BALANCE_MISMATCH
        assert res.is_fully_successful is False
        assert res.telegram_approved is True
        assert res.rest_verified_balance == Decimal("0.00")

        # Payout attempt preserved for manual review
        attempt = db.scalar(select(BinancePayoutAttempt).where(BinancePayoutAttempt.order_id == test_data["order"].internal_order_id))
        assert attempt.prodseller_deposit_approved is True
        assert attempt.prodseller_rest_verified_balance == Decimal("0.00")

    async def test_rest_balance_timeout_produces_verification_timeout(self, db, test_data):
        """REST balance endpoint times out -> VERIFICATION_TIMEOUT."""
        settings = Settings()
        tg_mock = _make_mock_tg_client()
        payout_mock = _make_mock_payout_service(db)
        provider_mock = MagicMock(spec=ProdSellerProvider)
        provider_mock.get_balance.side_effect = Exception("HTTP 504 Gateway Timeout")

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
            max_balance_retries=2,
            balance_retry_delay=0.01,
        )

        assert res.outcome == ProdSellerFundingOutcome.VERIFICATION_TIMEOUT
        assert res.is_fully_successful is False
        assert res.telegram_approved is True

    async def test_binance_failure_does_not_submit_order_id(self, db, test_data):
        """9. When Binance payout fails, NO Order ID is submitted to ProdSeller."""
        settings = Settings()
        tg_mock = _make_mock_tg_client()
        payout_mock = _make_mock_payout_service(db, status=_STATUS_FAILED)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        assert res.outcome == ProdSellerFundingOutcome.PAYOUT_FAILED
        assert res.telegram_submitted is False
        assert len(tg_mock.submitted_order_ids) == 0
        assert tg_mock.cancel_deposit.called

    async def test_telegram_failure_after_binance_success_does_not_trigger_second_payout(self, db, test_data):
        """10. Telegram network error after payout success does NOT trigger another payout."""
        settings = Settings()
        tg_mock = _make_mock_tg_client(fail_on_submit_tx=True)
        payout_mock = _make_mock_payout_service(db)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        assert res.outcome == ProdSellerFundingOutcome.TELEGRAM_FAILED
        assert res.binance_order_id == "457355940647018496"
        assert payout_mock.initiate_payout.call_count == 1

        # Second call to fund_prodseller detects existing payout and NEVER calls initiate_payout again!
        tg_mock_retry = _make_mock_tg_client(fail_on_submit_tx=False)
        orchestrator_retry = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock_retry,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res2 = await orchestrator_retry.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        # Resumed and completed without calling initiate_payout again!
        assert payout_mock.initiate_payout.call_count == 1
        assert res2.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert res2.binance_order_id == "457355940647018496"

    async def test_crash_recovery_resumes_telegram_submission(self, db, test_data):
        """11 & 12. Crash after payout but before Telegram: recovery submits existing Order ID."""
        settings = Settings()
        # Seed an existing attempt that was saved in DB before a crash
        attempt = BinancePayoutAttempt(
            order_id=test_data["order"].internal_order_id,
            reservation_id=test_data["reservation"].id,
            provider_id=test_data["provider"].id,
            request_id="req_pre_crash_123",
            merchant_send_id="send_pre_crash_123",
            recipient_uid="825959351",
            receive_type="BINANCE_ID",
            transfer_method="FUNDING_WALLET",
            currency="USDT",
            transfer_amount_usdt=Decimal("1.50"),
            fee_buffer_usdt=Decimal("0"),
            reservation_amount_usdt=Decimal("1.50"),
            fee_estimate_usdt=Decimal("0"),
            batch_name=f"SZ-{test_data['order'].internal_order_id}"[:32],
            system_status=_STATUS_SUCCESS,
            binance_order_id="PERSISTED_ORDER_778899",
            prodseller_order_id_submitted=False,
            prodseller_deposit_approved=False,
            initiated_at=datetime.now(UTC),
        )
        db.add(attempt)
        db.commit()

        tg_mock = _make_mock_tg_client()
        payout_mock = MagicMock(spec=BinancePayoutService)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        # Call resume_or_recover
        res = await orchestrator.resume_or_recover(attempt.id)

        assert res.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert res.binance_order_id == "PERSISTED_ORDER_778899"
        # Zero calls to Binance payout!
        assert payout_mock.initiate_payout.call_count == 0
        # Submitted the persisted Order ID
        assert tg_mock.submitted_order_ids == ["PERSISTED_ORDER_778899"]

    async def test_below_minimum_amount_rejected(self, db, test_data):
        """Amount below 0.1 USDT is rejected safely."""
        settings = Settings()
        tg_mock = _make_mock_tg_client()
        payout_mock = _make_mock_payout_service(db)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("0.05"),
        )

        assert res.outcome == ProdSellerFundingOutcome.PRECONDITION_FAILED
        assert "below minimum" in (res.error_message or "")
        assert payout_mock.initiate_payout.call_count == 0
        assert tg_mock.start_deposit.call_count == 0

    async def test_dry_run_mode(self, db, test_data):
        """13. Dry run mode outputs full plan without executing payment."""
        settings = Settings()
        tg_mock = _make_mock_tg_client()
        payout_mock = _make_mock_payout_service(db)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
            dry_run=True,
        )

        assert res.outcome == ProdSellerFundingOutcome.DRY_RUN
        assert res.is_dry_run is True
        assert payout_mock.initiate_payout.call_count == 0
        assert len(tg_mock.submitted_order_ids) == 0
        assert "DRY RUN" in res.details["mode"]
        assert res.details["amount_usdt"] == "1.5"

    async def test_idempotency_prevents_duplicate_payout(self, db, test_data):
        """13. Existing successful payout cannot be duplicated."""
        settings = Settings()
        # Seed pre-existing successful attempt with binance_order_id
        attempt = BinancePayoutAttempt(
            order_id=test_data["order"].internal_order_id,
            reservation_id=test_data["reservation"].id,
            provider_id=test_data["provider"].id,
            request_id="req_existing_123",
            merchant_send_id="send_existing_123",
            recipient_uid="825959351",
            receive_type="BINANCE_ID",
            transfer_method="FUNDING_WALLET",
            currency="USDT",
            transfer_amount_usdt=Decimal("1.50"),
            fee_buffer_usdt=Decimal("0"),
            reservation_amount_usdt=Decimal("1.50"),
            fee_estimate_usdt=Decimal("0"),
            batch_name=f"SZ-{test_data['order'].internal_order_id}"[:32],
            system_status=_STATUS_SUCCESS,
            binance_order_id="ALREADY_PAID_ORDER_123",
            prodseller_order_id_submitted=True,
            prodseller_deposit_approved=True,
            prodseller_credited_amount=Decimal("1.50"),
            prodseller_reported_balance=Decimal("1.50"),
            prodseller_rest_verified_balance=Decimal("1.50"),
            prodseller_balance_verified_at=datetime.now(UTC),
            initiated_at=datetime.now(UTC),
        )
        db.add(attempt)
        db.commit()

        tg_mock = _make_mock_tg_client()
        payout_mock = MagicMock(spec=BinancePayoutService)
        provider_mock = _make_mock_provider()

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=Decimal("1.50"),
        )

        # Returned existing state
        assert res.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert res.binance_order_id == "ALREADY_PAID_ORDER_123"
        # Zero calls to Binance payout!
        assert payout_mock.initiate_payout.call_count == 0

    async def test_decimal_precision_maintained(self, db, test_data):
        """16. Decimal arithmetic and precision are maintained without float conversion."""
        settings = Settings()
        amount = Decimal("2.3456")
        tg_mock = _make_mock_tg_client(credited_amount=amount, reported_balance=amount)
        payout_mock = _make_mock_payout_service(db, actual_order_id="DECIMAL_ORDER_1")
        provider_mock = _make_mock_provider(balance_usdt=amount)

        orchestrator = ProdSellerFundingOrchestrator(
            db=db,
            settings=settings,
            telegram_client=tg_mock,
            payout_service=payout_mock,
            provider_client=provider_mock,
        )

        res = await orchestrator.fund_prodseller(
            order=test_data["order"],
            reservation=test_data["reservation"],
            provider=test_data["provider"],
            amount_usdt=amount,
        )

        assert res.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED
        assert res.amount_usdt == amount
        assert isinstance(res.amount_usdt, Decimal)
        assert res.credited_amount == amount
        assert isinstance(res.credited_amount, Decimal)

    async def test_no_checkout_integration_triggered(self, db, test_data):
        """18. Hard safety: BINANCE_PAYOUT_ENABLED remains untouched, no checkout wiring."""
        settings = Settings()
        assert settings.binance_payout_enabled is False

        # Order status remains PAYMENT_CONFIRMED, not delivered or completed
        assert test_data["order"].status == "PAYMENT_CONFIRMED"
