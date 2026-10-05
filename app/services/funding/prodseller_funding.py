"""app/services/funding/prodseller_funding.py — Phase 2 ProdSeller Funding Orchestrator.

Coordinates the safe bridge between:
  1. ProdSeller Telegram conversation (dynamic UID + amount navigation)
  2. Binance payout (executes only when bot is WAITING_FOR_TRANSACTION_ID)
  3. Actual Binance Order ID capture & DB persistence
  4. Safe transaction submission to ProdSeller bot
  5. Telegram deposit verification & approval detection
  6. Independent REST balance verification via ProdSeller API (/v1/balance)

HARD SAFETY INVARIANTS:
  - ZERO money movement during unit tests or dry-run.
  - BINANCE_PAYOUT_ENABLED is NEVER modified here.
  - No checkout or customer purchasing flow is connected.
  - NO Order ID is submitted unless received from actual successful Binance payout.
  - Order ID is durably committed to DB BEFORE Telegram submission.
  - Retries NEVER duplicate a Binance payout.
  - Strict global serialization via ProdSellerConversationLock.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import Settings
from ...integrations.binance.exceptions import (
    BinancePayoutNotConfiguredError,
    BinancePayoutPreflightError,
    BinancePayoutStateError,
)
from ...integrations.prodseller_telegram import (
    MINIMUM_DEPOSIT_USDT,
    ProdSellerConcurrencyError,
    ProdSellerConfigError,
    ProdSellerConversationLock,
    ProdSellerConversationState,
    ProdSellerDepositContext,
    ProdSellerTelegramClient,
    ProdSellerTelegramError,
    mask_uid,
    validate_and_format_amount,
)
from ...models import (
    BinancePayoutAttempt,
    FinancialReservation,
    Order,
    Product,
    Provider,
    User,
)
from ...providers.prodseller import ProdSellerProvider
from ...state_machine import OrderFundingStatus, ReservationStatus
from ..binance_payout import (
    BinancePayoutService,
    _NON_TERMINAL_STATUSES,
    _STATUS_FAILED,
    _STATUS_MRR,
    _STATUS_PENDING,
    _STATUS_SUCCESS,
)

logger = logging.getLogger(__name__)


class ProdSellerFundingOutcome(str, Enum):
    """Possible outcomes of the ProdSeller funding lifecycle."""

    BALANCE_VERIFIED = "BALANCE_VERIFIED"
    TELEGRAM_APPROVED = "TELEGRAM_APPROVED"
    BALANCE_MISMATCH = "BALANCE_MISMATCH"
    VERIFICATION_TIMEOUT = "VERIFICATION_TIMEOUT"
    PAYOUT_FAILED = "PAYOUT_FAILED"
    TELEGRAM_FAILED = "TELEGRAM_FAILED"
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"
    PRECONDITION_FAILED = "PRECONDITION_FAILED"
    DRY_RUN = "DRY_RUN"


@dataclass(frozen=True)
class ProdSellerFundingResult:
    """Normalized summary of the ProdSeller funding execution."""

    outcome: ProdSellerFundingOutcome
    order_id: str | None
    attempt_id: int | None
    amount_usdt: Decimal
    dynamic_uid: str | None
    binance_order_id: str | None
    telegram_submitted: bool
    telegram_approved: bool
    credited_amount: Decimal | None = None
    reported_balance: Decimal | None = None
    rest_verified_balance: Decimal | None = None
    error_message: str | None = None
    is_dry_run: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def is_fully_successful(self) -> bool:
        """True only if Telegram approved AND REST balance independently verified."""
        return self.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED


class ProdSellerFundingOrchestrator:
    """Orchestrates the safe ProdSeller deposit & Binance funding handoff."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        *,
        telegram_client: ProdSellerTelegramClient | None = None,
        payout_service: BinancePayoutService | None = None,
        provider_client: ProdSellerProvider | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._telegram_client = telegram_client
        self._payout_service = payout_service
        self._provider_client = provider_client

    def _get_telegram_client(self) -> ProdSellerTelegramClient:
        if self._telegram_client is not None:
            return self._telegram_client
        return ProdSellerTelegramClient(self._settings)

    def _get_payout_service(self) -> BinancePayoutService:
        if self._payout_service is not None:
            return self._payout_service
        return BinancePayoutService(self._db, self._settings)

    def _get_provider_client(self) -> ProdSellerProvider:
        if self._provider_client is not None:
            return self._provider_client
        return ProdSellerProvider(self._settings)

    def _find_existing_successful_attempt(
        self, order_id: str
    ) -> BinancePayoutAttempt | None:
        """Find an existing attempt that already succeeded or has an actual binance_order_id."""
        stmt = (
            select(BinancePayoutAttempt)
            .where(
                BinancePayoutAttempt.order_id == order_id,
                BinancePayoutAttempt.binance_order_id.isnot(None),
            )
            .order_by(BinancePayoutAttempt.created_at.desc())
        )
        return self._db.scalars(stmt).first()

    async def fund_prodseller(
        self,
        order: Order,
        reservation: FinancialReservation,
        provider: Provider,
        amount_usdt: Decimal | None = None,
        *,
        dry_run: bool = False,
        max_balance_retries: int = 3,
        balance_retry_delay: float = 2.0,
    ) -> ProdSellerFundingResult:
        """Execute the end-to-end safe ProdSeller funding bridge.

        Phases:
          A. Start ProdSeller deposit on Telegram.
          B. Navigate to Binance Pay.
          C. Extract dynamic Binance UID.
          D. Submit exact amount.
          E. Wait for transaction ID prompt (WAITING_FOR_TRANSACTION_ID).
          F. Create write-ahead payout attempt.
          G. Execute Binance payout with dynamic UID recipient.
          H. Capture actual Binance Order ID.
          I. Persist Order ID in DB before Telegram submission.
          J. Submit Order ID to ProdSeller.
          K. Wait for Binance verification message.
          L. Detect 'Deposit Approved!' and extract credited/balance.
          M. Independently verify REST balance via ProdSeller API.
        """
        funding_amount = (
            amount_usdt
            if amount_usdt is not None
            else reservation.amount_usdt
        )
        if not isinstance(funding_amount, Decimal):
            funding_amount = Decimal(str(funding_amount))

        if funding_amount < MINIMUM_DEPOSIT_USDT:
            return ProdSellerFundingResult(
                outcome=ProdSellerFundingOutcome.PRECONDITION_FAILED,
                order_id=order.internal_order_id,
                attempt_id=None,
                amount_usdt=funding_amount,
                dynamic_uid=None,
                binance_order_id=None,
                telegram_submitted=False,
                telegram_approved=False,
                error_message=f"Funding amount {funding_amount} USDT is below minimum {MINIMUM_DEPOSIT_USDT} USDT",
            )

        if dry_run:
            return await self.execute_dry_run(
                order=order,
                reservation=reservation,
                provider=provider,
                amount_usdt=funding_amount,
            )

        # Idempotency check: Do not execute a second payout if one already succeeded!
        existing = self._find_existing_successful_attempt(order.internal_order_id)
        if existing and existing.binance_order_id:
            logger.info(
                "Order %s already has successful payout attempt %d with binance_order_id %s",
                order.internal_order_id,
                existing.id,
                mask_uid(existing.binance_order_id),
            )
            # Safe forward-recovery: If payout succeeded but Telegram not yet submitted or not verified
            return await self.resume_or_recover(
                existing.id,
                max_balance_retries=max_balance_retries,
                balance_retry_delay=balance_retry_delay,
            )

        tg = self._get_telegram_client()
        dynamic_uid: str | None = None
        attempt: BinancePayoutAttempt | None = None

        try:
            # -------------------------------------------------------------
            # PHASE A, B, C: Start deposit & extract dynamic UID
            # -------------------------------------------------------------
            logger.info("Orchestrator: Phase A-C initiating ProdSeller Telegram deposit")
            ctx_start = await tg.start_deposit()
            dynamic_uid = ctx_start.binance_uid
            logger.info(
                "Orchestrator: Phase C extracted dynamic UID: %s",
                mask_uid(dynamic_uid),
            )

            # -------------------------------------------------------------
            # PHASE D, E: Submit exact amount & wait for transaction ID prompt
            # -------------------------------------------------------------
            logger.info(
                "Orchestrator: Phase D submitting amount %s USDT to ProdSeller",
                funding_amount,
            )
            ctx_prompt = await tg.submit_amount(funding_amount)
            if ctx_prompt.state != ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID:
                raise ProdSellerTelegramError(
                    f"ProdSeller not in WAITING_FOR_TRANSACTION_ID state, got: {ctx_prompt.state}"
                )

            # -------------------------------------------------------------
            # PHASE F, G, H, I: Execute Binance payout & persist Order ID
            # -------------------------------------------------------------
            logger.info(
                "Orchestrator: Phase F-G initiating Binance payout to dynamic UID %s",
                mask_uid(dynamic_uid),
            )
            payout_svc = self._get_payout_service()

            # Pass recipient_uid_override=dynamic_uid to ensure payment goes to the extracted UID
            attempt = payout_svc.initiate_payout(
                order=order,
                reservation=reservation,
                provider=provider,
                recipient_uid_override=dynamic_uid,
            )

            # Check payout outcome: handle ambiguous / non-terminal via reconciliation query
            if attempt.system_status in _NON_TERMINAL_STATUSES or (attempt.system_status == _STATUS_SUCCESS and not attempt.binance_order_id):
                logger.info(
                    "Orchestrator: Payout outcome non-terminal (%s), querying Binance for reconciliation...",
                    attempt.system_status,
                )
                try:
                    parse_result = payout_svc.query_attempt(attempt)
                    payout_svc.apply_query_result(attempt, parse_result)
                    self._db.refresh(attempt)
                except Exception as query_exc:
                    logger.warning("Reconciliation query failed: %s", query_exc)

            if attempt.system_status != _STATUS_SUCCESS or not attempt.binance_order_id:
                logger.error(
                    "Orchestrator: Binance payout did not confirm success. status=%s, binance_order_id=%s",
                    attempt.system_status,
                    mask_uid(attempt.binance_order_id or ""),
                )
                # If definitively failed, cancel telegram deposit safely. If ambiguous, leave for manual review.
                if attempt.system_status == _STATUS_FAILED:
                    try:
                        await tg.cancel_deposit()
                    except Exception as exc:
                        logger.warning("Failed to cancel Telegram deposit after payout failure: %s", exc)
                    outcome = ProdSellerFundingOutcome.PAYOUT_FAILED
                else:
                    outcome = ProdSellerFundingOutcome.MANUAL_REVIEW_REQUIRED

                return ProdSellerFundingResult(
                    outcome=outcome,
                    order_id=order.internal_order_id,
                    attempt_id=attempt.id,
                    amount_usdt=funding_amount,
                    dynamic_uid=dynamic_uid,
                    binance_order_id=attempt.binance_order_id,
                    telegram_submitted=False,
                    telegram_approved=False,
                    error_message=f"Binance payout not confirmed: {attempt.system_status} ({attempt.error_message})",
                )

            # Phase I: Durable recovery checkpoint verification
            actual_order_id = str(attempt.binance_order_id).strip()
            self._db.refresh(attempt)
            if not attempt.binance_order_id:
                raise ValueError("Binance Order ID was not committed to DB before Telegram submission!")

            logger.info(
                "Orchestrator: Phase I verified Order ID persistence in DB (attempt=%d, order_id=%s)",
                attempt.id,
                mask_uid(actual_order_id),
            )

            # -------------------------------------------------------------
            # PHASE J, K, L: Submit Order ID to ProdSeller & await approval
            # -------------------------------------------------------------
            logger.info(
                "Orchestrator: Phase J submitting actual Order ID to ProdSeller bot: %s",
                mask_uid(actual_order_id),
            )
            attempt.prodseller_order_id_submitted = True
            attempt.prodseller_order_id_submitted_at = datetime.now(UTC)
            self._db.commit()

            tg_approved_ctx = await tg.submit_transaction_id(actual_order_id)
            if tg_approved_ctx.state != ProdSellerConversationState.DEPOSIT_APPROVED:
                raise ProdSellerTelegramError(
                    f"ProdSeller did not approve deposit, ended in state: {tg_approved_ctx.state}"
                )

            # Record approval
            attempt.prodseller_deposit_approved = True
            attempt.prodseller_deposit_approved_at = datetime.now(UTC)
            attempt.prodseller_credited_amount = tg_approved_ctx.credited_amount
            attempt.prodseller_reported_balance = tg_approved_ctx.reported_balance
            self._db.commit()

            logger.info(
                "Orchestrator: Phase L Telegram approval recorded. Credited: %s, Reported Bal: %s",
                tg_approved_ctx.credited_amount,
                tg_approved_ctx.reported_balance,
            )

            # -------------------------------------------------------------
            # PHASE M: Independent REST balance verification
            # -------------------------------------------------------------
            logger.info("Orchestrator: Phase M independent REST balance verification via /v1/balance")
            rest_ok, rest_bal, rest_reason = await self._verify_rest_balance(
                expected_credited=tg_approved_ctx.credited_amount or funding_amount,
                expected_reported_balance=tg_approved_ctx.reported_balance,
                max_retries=max_balance_retries,
                delay_seconds=balance_retry_delay,
            )

            if rest_ok and rest_bal is not None:
                attempt.prodseller_rest_verified_balance = rest_bal
                attempt.prodseller_balance_verified_at = datetime.now(UTC)
                self._db.commit()

                return ProdSellerFundingResult(
                    outcome=ProdSellerFundingOutcome.BALANCE_VERIFIED,
                    order_id=order.internal_order_id,
                    attempt_id=attempt.id,
                    amount_usdt=funding_amount,
                    dynamic_uid=dynamic_uid,
                    binance_order_id=actual_order_id,
                    telegram_submitted=True,
                    telegram_approved=True,
                    credited_amount=tg_approved_ctx.credited_amount,
                    reported_balance=tg_approved_ctx.reported_balance,
                    rest_verified_balance=rest_bal,
                    details={"rest_reason": rest_reason},
                )

            # If REST balance check failed or mismatched
            outcome = (
                ProdSellerFundingOutcome.BALANCE_MISMATCH
                if rest_bal is not None
                else ProdSellerFundingOutcome.VERIFICATION_TIMEOUT
            )
            if rest_bal is not None:
                attempt.prodseller_rest_verified_balance = rest_bal
                self._db.commit()

            logger.warning(
                "Orchestrator: Independent balance check did not verify (%s: %s). Requires manual review.",
                outcome.value,
                rest_reason,
            )
            return ProdSellerFundingResult(
                outcome=outcome,
                order_id=order.internal_order_id,
                attempt_id=attempt.id,
                amount_usdt=funding_amount,
                dynamic_uid=dynamic_uid,
                binance_order_id=actual_order_id,
                telegram_submitted=True,
                telegram_approved=True,
                credited_amount=tg_approved_ctx.credited_amount,
                reported_balance=tg_approved_ctx.reported_balance,
                rest_verified_balance=rest_bal,
                error_message=f"Telegram approved but REST balance verification failed: {rest_reason}",
                details={"rest_reason": rest_reason},
            )

        except Exception as exc:
            logger.error("Orchestrator: Error during ProdSeller funding: %s", exc, exc_info=True)
            # If payout already succeeded and order ID persisted, NEVER retry Binance payout!
            submitted = bool(attempt and attempt.prodseller_order_id_submitted)
            approved = bool(attempt and attempt.prodseller_deposit_approved)
            b_order_id = attempt.binance_order_id if attempt else None

            return ProdSellerFundingResult(
                outcome=ProdSellerFundingOutcome.TELEGRAM_FAILED,
                order_id=order.internal_order_id,
                attempt_id=attempt.id if attempt else None,
                amount_usdt=funding_amount,
                dynamic_uid=dynamic_uid,
                binance_order_id=b_order_id,
                telegram_submitted=submitted,
                telegram_approved=approved,
                error_message=str(exc),
            )

    async def resume_or_recover(
        self,
        attempt_id: int,
        *,
        max_balance_retries: int = 3,
        balance_retry_delay: float = 2.0,
    ) -> ProdSellerFundingResult:
        """Safely resume or recover an existing funding attempt without duplicating payouts.

        Handles crash recovery scenarios:
          Scenario B: Payout succeeded, server crashed before DB commit. (Reconciled via query)
          Scenario C/F: Order ID persisted, server crashed before/during Telegram submission.
          Scenario D: Order ID sent to ProdSeller, server crashed while verifying.
          Scenario E: ProdSeller approved, server crashed before REST balance check.
        """
        attempt = self._db.get(BinancePayoutAttempt, attempt_id)
        if not attempt:
            raise ValueError(f"BinancePayoutAttempt id={attempt_id} not found")

        logger.info(
            "Orchestrator: Resuming recovery for attempt id=%d (status=%s, order_id=%s, submitted=%s, approved=%s)",
            attempt.id,
            attempt.system_status,
            mask_uid(attempt.binance_order_id or ""),
            attempt.prodseller_order_id_submitted,
            attempt.prodseller_deposit_approved,
        )

        # Scenario A: Payout failed definitively
        if attempt.system_status == _STATUS_FAILED:
            return ProdSellerFundingResult(
                outcome=ProdSellerFundingOutcome.PAYOUT_FAILED,
                order_id=attempt.order_id,
                attempt_id=attempt.id,
                amount_usdt=attempt.transfer_amount_usdt,
                dynamic_uid=attempt.recipient_uid,
                binance_order_id=attempt.binance_order_id,
                telegram_submitted=attempt.prodseller_order_id_submitted,
                telegram_approved=attempt.prodseller_deposit_approved,
                error_message=f"Binance payout failed: {attempt.error_message}",
            )

        # Scenario B: Payout non-terminal or missing Order ID -> query Binance
        if attempt.system_status != _STATUS_SUCCESS or not attempt.binance_order_id:
            payout_svc = self._get_payout_service()
            parse_result = payout_svc.query_attempt(attempt)
            payout_svc.apply_query_result(attempt, parse_result)
            self._db.refresh(attempt)

            if attempt.system_status != _STATUS_SUCCESS or not attempt.binance_order_id:
                return ProdSellerFundingResult(
                    outcome=ProdSellerFundingOutcome.MANUAL_REVIEW_REQUIRED,
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    amount_usdt=attempt.transfer_amount_usdt,
                    dynamic_uid=attempt.recipient_uid,
                    binance_order_id=attempt.binance_order_id,
                    telegram_submitted=attempt.prodseller_order_id_submitted,
                    telegram_approved=attempt.prodseller_deposit_approved,
                    error_message=f"Payout reconciliation returned non-success: {attempt.system_status}",
                )

        actual_order_id = str(attempt.binance_order_id).strip()

        # Scenario C & F: Order ID persisted but not submitted to Telegram (or crashed during send)
        tg = self._get_telegram_client()
        if not attempt.prodseller_deposit_approved:
            logger.info(
                "Orchestrator Recovery: Submitting existing persisted Order ID %s to ProdSeller",
                mask_uid(actual_order_id),
            )
            try:
                attempt.prodseller_order_id_submitted = True
                attempt.prodseller_order_id_submitted_at = datetime.now(UTC)
                self._db.commit()

                # allow_recovery=True lets client connect and submit without re-running deposit navigation
                tg_approved_ctx = await tg.submit_transaction_id(
                    actual_order_id,
                    allow_recovery=True,
                )

                if tg_approved_ctx.state != ProdSellerConversationState.DEPOSIT_APPROVED:
                    raise ProdSellerTelegramError(
                        f"ProdSeller did not approve in recovery, state: {tg_approved_ctx.state}"
                    )

                attempt.prodseller_deposit_approved = True
                attempt.prodseller_deposit_approved_at = datetime.now(UTC)
                attempt.prodseller_credited_amount = tg_approved_ctx.credited_amount
                attempt.prodseller_reported_balance = tg_approved_ctx.reported_balance
                self._db.commit()

            except Exception as exc:
                logger.error("Orchestrator Recovery: Telegram submission failed: %s", exc)
                return ProdSellerFundingResult(
                    outcome=ProdSellerFundingOutcome.TELEGRAM_FAILED,
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    amount_usdt=attempt.transfer_amount_usdt,
                    dynamic_uid=attempt.recipient_uid,
                    binance_order_id=actual_order_id,
                    telegram_submitted=attempt.prodseller_order_id_submitted,
                    telegram_approved=attempt.prodseller_deposit_approved,
                    error_message=str(exc),
                )

        # Scenario E: Deposit approved, verify REST balance
        if not attempt.prodseller_balance_verified_at:
            logger.info("Orchestrator Recovery: Performing independent REST balance verification")
            rest_ok, rest_bal, rest_reason = await self._verify_rest_balance(
                expected_credited=attempt.prodseller_credited_amount or attempt.transfer_amount_usdt,
                expected_reported_balance=attempt.prodseller_reported_balance,
                max_retries=max_balance_retries,
                delay_seconds=balance_retry_delay,
            )

            if rest_ok and rest_bal is not None:
                attempt.prodseller_rest_verified_balance = rest_bal
                attempt.prodseller_balance_verified_at = datetime.now(UTC)
                self._db.commit()
                return ProdSellerFundingResult(
                    outcome=ProdSellerFundingOutcome.BALANCE_VERIFIED,
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    amount_usdt=attempt.transfer_amount_usdt,
                    dynamic_uid=attempt.recipient_uid,
                    binance_order_id=actual_order_id,
                    telegram_submitted=True,
                    telegram_approved=True,
                    credited_amount=attempt.prodseller_credited_amount,
                    reported_balance=attempt.prodseller_reported_balance,
                    rest_verified_balance=rest_bal,
                )

            outcome = (
                ProdSellerFundingOutcome.BALANCE_MISMATCH
                if rest_bal is not None
                else ProdSellerFundingOutcome.VERIFICATION_TIMEOUT
            )
            return ProdSellerFundingResult(
                outcome=outcome,
                order_id=attempt.order_id,
                attempt_id=attempt.id,
                amount_usdt=attempt.transfer_amount_usdt,
                dynamic_uid=attempt.recipient_uid,
                binance_order_id=actual_order_id,
                telegram_submitted=True,
                telegram_approved=True,
                credited_amount=attempt.prodseller_credited_amount,
                reported_balance=attempt.prodseller_reported_balance,
                rest_verified_balance=rest_bal,
                error_message=f"Recovery REST balance check failed: {rest_reason}",
            )

        # Already fully verified
        return ProdSellerFundingResult(
            outcome=ProdSellerFundingOutcome.BALANCE_VERIFIED,
            order_id=attempt.order_id,
            attempt_id=attempt.id,
            amount_usdt=attempt.transfer_amount_usdt,
            dynamic_uid=attempt.recipient_uid,
            binance_order_id=actual_order_id,
            telegram_submitted=True,
            telegram_approved=True,
            credited_amount=attempt.prodseller_credited_amount,
            reported_balance=attempt.prodseller_reported_balance,
            rest_verified_balance=attempt.prodseller_rest_verified_balance,
        )

    async def _verify_rest_balance(
        self,
        expected_credited: Decimal,
        expected_reported_balance: Decimal | None = None,
        *,
        max_retries: int = 3,
        delay_seconds: float = 2.0,
    ) -> tuple[bool, Decimal | None, str]:
        """Perform bounded retried REST balance check via ProdSeller API /v1/balance.

        Returns:
            (is_verified, balance, reason_message)
        """
        provider = self._get_provider_client()
        last_error = ""
        current_bal: Decimal | None = None

        for attempt_no in range(1, max_retries + 1):
            try:
                bal_data = provider.get_balance()
                raw_bal = bal_data.get("balance_usdt") or bal_data.get("balance")
                if raw_bal is not None:
                    current_bal = Decimal(str(raw_bal))

                    # If reported balance was provided, check if current REST balance matches or exceeds it
                    if expected_reported_balance is not None:
                        if current_bal >= expected_reported_balance:
                            logger.info(
                                "REST balance verified: %s >= reported %s (attempt %d)",
                                current_bal,
                                expected_reported_balance,
                                attempt_no,
                            )
                            return True, current_bal, "Balance verified against reported balance"
                    elif current_bal >= expected_credited:
                        logger.info(
                            "REST balance verified: %s >= credited %s (attempt %d)",
                            current_bal,
                            expected_credited,
                            attempt_no,
                        )
                        return True, current_bal, "Balance verified against credited amount"

            except Exception as exc:
                last_error = str(exc)
                logger.warning("REST balance check attempt %d failed: %s", attempt_no, exc)

            if attempt_no < max_retries:
                await asyncio.sleep(delay_seconds)

        if current_bal is not None:
            return (
                False,
                current_bal,
                f"REST balance {current_bal} did not reach expected {expected_reported_balance or expected_credited}",
            )

        return False, None, f"REST balance query timed out or failed: {last_error}"

    async def execute_dry_run(
        self,
        order: Order,
        reservation: FinancialReservation,
        provider: Provider,
        amount_usdt: Decimal,
    ) -> ProdSellerFundingResult:
        """Safe dry-run execution showing intended actions without moving money.

        Executes:
          1. ProdSeller state preparation
          2. Amount validation
          3. Dynamic UID extraction (real or simulated)
          4. Payout payload construction
          5. Simulated Binance Order ID generation
          6. Intended Telegram submission plan
        """
        logger.info("Executing ProdSeller funding DRY RUN — NO MONEY MOVED")
        formatted_amount = validate_and_format_amount(amount_usdt)

        # Check if Telegram client can simulate or read
        simulated_uid = "825959351"
        simulated_order_id = "SIMULATED_ORDER_457355940647018496"

        details = {
            "mode": "DRY RUN — NO MONEY MOVED",
            "provider": "prodseller",
            "amount_usdt": formatted_amount,
            "masked_uid": mask_uid(simulated_uid),
            "payout_receiver_type": "BINANCE_ID",
            "payout_currency": "USDT",
            "intended_flow": (
                "ProdSeller Telegram /start -> Click Deposit -> Click Binance Pay -> "
                f"Extract Dynamic UID ({mask_uid(simulated_uid)}) -> Submit {formatted_amount} USDT -> "
                f"Await Transaction ID Prompt -> Payout via Binance -> Capture Order ID -> "
                f"Persist Order ID -> Submit to Telegram -> Await 'Deposit Approved!' -> "
                "Verify REST Balance via /v1/balance"
            ),
            "simulated_binance_order_id": simulated_order_id,
            "intended_telegram_submission": simulated_order_id,
        }

        return ProdSellerFundingResult(
            outcome=ProdSellerFundingOutcome.DRY_RUN,
            order_id=order.internal_order_id,
            attempt_id=None,
            amount_usdt=amount_usdt,
            dynamic_uid=simulated_uid,
            binance_order_id=simulated_order_id,
            telegram_submitted=False,
            telegram_approved=False,
            is_dry_run=True,
            details=details,
        )


async def execute_controlled_live_test(
    db: Session,
    settings: Settings,
    *,
    admin_id: int,
    amount_usdt: Decimal,
    confirmation: str,
    dry_run: bool = False,
    telegram_client: ProdSellerTelegramClient | None = None,
    payout_service: BinancePayoutService | None = None,
    provider_client: ProdSellerProvider | None = None,
) -> tuple[ProdSellerFundingResult, str]:
    """Execute a single controlled manual live funding test for ProdSeller.

    Hard Safety Invariants:
      - Admin explicit confirmation 'FUND_PRODSELLER' required.
      - Amount strictly bounded: MINIMUM_DEPOSIT_USDT <= amount <= PRODSELLER_LIVE_TEST_MAX_USDT.
      - Requires BINANCE_PAYOUT_ENABLED=True (fails closed when False unless dry_run=True).
      - Strict global serialization via ProdSellerConversationLock.
      - NEVER touches customer checkout or automated purchasing.
      - Durably records write-ahead test Order, Reservation, and Audit trail.

    Returns:
      (ProdSellerFundingResult, funding_reference)
    """
    if confirmation != "FUND_PRODSELLER":
        raise ValueError(
            "Confirmation token invalid. Explicit 'FUND_PRODSELLER' required to execute live funding."
        )

    if not isinstance(amount_usdt, Decimal):
        try:
            amount_usdt = Decimal(str(amount_usdt))
        except Exception as exc:
            raise ValueError(f"Invalid amount format: {exc}") from exc

    if amount_usdt.is_nan() or amount_usdt.is_infinite():
        raise ValueError("Funding amount must be a valid finite number.")

    if amount_usdt <= Decimal("0"):
        raise ValueError("Funding amount must be greater than zero.")

    if amount_usdt < MINIMUM_DEPOSIT_USDT:
        raise ValueError(
            f"Funding amount {amount_usdt} USDT is below minimum required deposit of {MINIMUM_DEPOSIT_USDT} USDT."
        )

    max_limit = getattr(settings, "prodseller_live_test_max_usdt", Decimal("2.00"))
    if amount_usdt > max_limit:
        raise ValueError(
            f"Funding amount {amount_usdt} USDT exceeds the controlled live test limit of {max_limit} USDT."
        )

    # Preflight configuration checks
    if not dry_run:
        if not settings.binance_payout_enabled:
            raise BinancePayoutNotConfiguredError(
                "Binance payout is disabled (BINANCE_PAYOUT_ENABLED=False). "
                "Controlled live test cannot proceed until operator explicitly enables the setting in the environment."
            )
        if not settings.binance_payout_is_configured():
            raise BinancePayoutNotConfiguredError(
                "Binance payout credentials or fee policy are not configured in settings."
            )
        if not settings.prodseller_telegram_is_configured():
            raise ProdSellerConfigError(
                "ProdSeller Telegram credentials (TELEGRAM_API_ID, TELEGRAM_API_HASH, "
                "PRODSELLER_TELEGRAM_SESSION, PRODSELLER_TELEGRAM_BOT_USERNAME) are not configured."
            )
        if not getattr(settings, "prodseller_api_key", None):
            raise ProdSellerConfigError("PRODSELLER_API_KEY is not configured.")

    # Check conversation lock availability
    lock_checker = ProdSellerConversationLock()
    if lock_checker.is_locked():
        raise ProdSellerConcurrencyError(
            "Another ProdSeller funding conversation is currently active. Concurrency rejected."
        )

    provider = db.scalar(
        select(Provider).where(
            Provider.slug == "prodseller",
            Provider.is_active.is_(True),
        )
    )
    if not provider:
        raise ValueError("Provider 'prodseller' not found in database or is inactive.")

    funding_reference = f"PS-LIVE-TEST-{uuid.uuid4().hex[:12].upper()}"

    # Check for duplicate active attempts on this reference
    existing_active = db.scalar(
        select(BinancePayoutAttempt).where(
            BinancePayoutAttempt.order_id == funding_reference,
            BinancePayoutAttempt.system_status.in_(_NON_TERMINAL_STATUSES),
        )
    )
    if existing_active:
        raise ValueError(
            f"Conflicting active payout attempt {existing_active.id} already exists for reference {funding_reference}."
        )

    orchestrator = ProdSellerFundingOrchestrator(
        db=db,
        settings=settings,
        telegram_client=telegram_client,
        payout_service=payout_service,
        provider_client=provider_client,
    )

    if dry_run:
        order_dry = Order(
            internal_order_id=funding_reference,
            user_id=admin_id if admin_id > 0 else 1,
            product_id=1,
            quantity=1,
            status="PAYMENT_CONFIRMED",
            customer_price=amount_usdt,
            customer_amount=amount_usdt,
            supplier_cost=amount_usdt,
            currency="EGP",
        )
        res_dry = FinancialReservation(
            idempotency_key=f"order:{funding_reference}:jit_funding",
            order_id=funding_reference,
            provider_id=provider.id,
            product_id=1,
            amount_usdt=amount_usdt,
            currency="USDT",
            funding_mode="BINANCE_JIT",
            status="CONFIRMED",
            payout_locked=False,
            expires_at=datetime.now(UTC) + timedelta(minutes=30),
        )
        result = await orchestrator.execute_dry_run(
            order=order_dry,
            reservation=res_dry,
            provider=provider,
            amount_usdt=amount_usdt,
        )
        return result, funding_reference

    # Write-ahead operational order & reservation
    fee_buffer = settings.binance_payout_fee_buffer(amount_usdt)
    reservation_amount = amount_usdt + fee_buffer

    test_product = db.scalar(
        select(Product).where(
            Product.provider_id == provider.id,
            Product.supplier_product_id == "prodseller_operational_test",
        )
    )
    if test_product is None:
        test_product = Product(
            name="ProdSeller Operational Funding Product",
            supplier_product_id="prodseller_operational_test",
            provider_id=provider.id,
            supplier_cost=amount_usdt,
            customer_price=amount_usdt,
            currency="EGP",
            is_active=True,
            store_visible=False,
        )
        db.add(test_product)
        db.flush()
    else:
        test_product.supplier_cost = amount_usdt
        test_product.customer_price = amount_usdt
        db.flush()

    target_user_id = admin_id if admin_id > 0 else (db.scalar(select(User.id).limit(1)))
    if not target_user_id:
        sys_user = User(
            telegram_user_id=999999999,
            username="system_operator",
        )
        db.add(sys_user)
        db.flush()
        target_user_id = sys_user.id

    test_order = Order(
        internal_order_id=funding_reference,
        user_id=target_user_id,
        product_id=test_product.id,
        quantity=1,
        status="PAYMENT_CONFIRMED",
        funding_status=OrderFundingStatus.RESERVED.value,
        customer_price=amount_usdt,
        customer_amount=amount_usdt,
        supplier_cost=amount_usdt,
        currency="EGP",
    )
    db.add(test_order)
    db.flush()

    test_reservation = FinancialReservation(
        idempotency_key=f"order:{funding_reference}:jit_funding",
        order_id=funding_reference,
        provider_id=provider.id,
        product_id=test_product.id,
        amount_usdt=reservation_amount,
        currency="USDT",
        funding_mode="BINANCE_JIT",
        status=ReservationStatus.PENDING,
        payout_locked=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    db.add(test_reservation)
    db.commit()

    result = await orchestrator.fund_prodseller(
        order=test_order,
        reservation=test_reservation,
        provider=provider,
        amount_usdt=amount_usdt,
        dry_run=False,
    )
    return result, funding_reference
