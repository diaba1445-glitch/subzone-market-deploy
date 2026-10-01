"""app/services/binance_payout.py — Phase 5 Binance JIT Payout Service.

Orchestrates write-ahead DB recording, Binance payout initiation,
response parsing, state machine transitions, and reservation management
for the BINANCE_JIT funding path.

Write-Ahead Safety:
    STEP 4 (write-ahead TX):
        Lock Order FOR UPDATE
        Lock Reservation FOR UPDATE
        Check no existing active attempt
        Set reservation.payout_locked = True
        INSERT BinancePayoutAttempt (system_status=PENDING)
        Set Order.funding_status = FUNDING_PENDING
        COMMIT  <- durably committed BEFORE any network call
    STEP 5: record initiated_at
    STEP 6: call Binance API
    STEP 7 (outcome TX): update outcome, COMMIT

Security:
    - Payout API secret: never logged, never stored, never returned.
    - recipient_uid: immutable snapshot at creation; never updated.
    - error_message: sanitized before storage.
"""
from __future__ import annotations

import logging
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..integrations.binance.client import BinancePayClient
from ..integrations.binance.exceptions import (
    BinancePayAuthError,
    BinancePayoutNotConfiguredError,
    BinancePayoutPreflightError,
    BinancePayoutStateError,
)
from ..logging_config import log_event
from ..models import BinancePayoutAttempt, FinancialReservation, Order
from ..state_machine import (
    BINANCE_JIT_SUPPORTED_SLUGS,
    OrderFundingStatus,
    ReservationStatus,
)
from .reservation_service import ReservationError, ReservationService

if TYPE_CHECKING:
    from ..config import Settings
    from ..models import Provider

logger = logging.getLogger(__name__)

_STATUS_PENDING      = "PENDING"
_STATUS_UNKNOWN      = "UNKNOWN"
_STATUS_PART_SUCCESS = "PART_SUCCESS"
_STATUS_MRR          = "MANUAL_REVIEW_REQUIRED"
_STATUS_SUCCESS      = "SUCCESS"
_STATUS_FAILED       = "FAILED"

_TERMINAL_STATUSES: frozenset[str]     = frozenset({_STATUS_SUCCESS, _STATUS_FAILED})
_NON_TERMINAL_STATUSES: frozenset[str] = frozenset({
    _STATUS_PENDING, _STATUS_UNKNOWN, _STATUS_PART_SUCCESS, _STATUS_MRR,
})

_BATCH_ACCEPTED     = "ACCEPTED"
_BATCH_PROCESSING   = "PROCESSING"
_BATCH_SUCCESS      = "SUCCESS"
_BATCH_PART_SUCCESS = "PART_SUCCESS"
_BATCH_FAILED       = "FAILED"
_BATCH_CANCELED     = "CANCELED"

_ITEM_SUCCESS          = "SUCCESS"
_ITEM_FAIL             = "FAIL"
_ITEM_AWAITING_RECEIPT = "AWAITING_RECEIPT"
_ITEM_REFUNDED         = "REFUNDED"


class PayoutParseResult:
    """Parsed outcome of a Binance payout initiation or query response."""

    __slots__ = (
        "system_status", "batch_status", "item_status",
        "accepted_at", "confirmed_at", "failed_at",
        "actual_fee_usdt", "error_code", "error_message",
        "binance_order_id",
    )

    def __init__(
        self,
        system_status: str,
        batch_status: str | None = None,
        item_status: str | None = None,
        accepted_at: datetime | None = None,
        confirmed_at: datetime | None = None,
        failed_at: datetime | None = None,
        actual_fee_usdt: Decimal | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        binance_order_id: str | None = None,
    ) -> None:
        self.system_status    = system_status
        self.batch_status     = batch_status
        self.item_status      = item_status
        self.accepted_at      = accepted_at
        self.confirmed_at     = confirmed_at
        self.failed_at        = failed_at
        self.actual_fee_usdt  = actual_fee_usdt
        self.error_code       = error_code
        self.error_message    = error_message
        self.binance_order_id = binance_order_id


class BinancePayoutService:
    """Orchestrates JIT payout attempts for BINANCE_JIT orders."""

    def __init__(
        self,
        db: Session,
        settings: "Settings",
        client: BinancePayClient | None = None,
    ) -> None:
        self._db       = db
        self._settings = settings
        self._client   = client

    def _get_client(self) -> BinancePayClient:
        if self._client is None:
            self._client = BinancePayClient(self._settings)
        return self._client

    def initiate_payout(
        self,
        *,
        order: Order,
        reservation: FinancialReservation,
        provider: "Provider",
        recipient_uid_override: str | None = None,
    ) -> BinancePayoutAttempt:
        """Initiate a JIT payout. Returns the attempt after applying outcome."""
        # Check idempotency first: if an active attempt already exists, return it.
        # This must run BEFORE precondition validation so that a retry on a
        # payout_locked reservation returns the existing attempt rather than raising.
        existing = self._find_active_attempt(order.internal_order_id)
        if existing is not None:
            logger.info(
                "payout_attempt_already_active order_id=%s attempt_id=%s status=%s",
                order.internal_order_id, existing.id, existing.system_status,
            )
            return existing

        self._validate_preconditions(order, reservation, provider)

        transfer_amount    = self._compute_transfer_amount(order)
        fee_buffer         = self._settings.binance_payout_fee_buffer(transfer_amount)
        reservation_amount = transfer_amount + fee_buffer

        if abs(reservation.amount_usdt - reservation_amount) > Decimal("0.00000001"):
            raise BinancePayoutPreflightError(
                f"Reservation amount mismatch: reservation has "
                f"{reservation.amount_usdt} USDT but expected "
                f"{reservation_amount} USDT "
                f"(transfer={transfer_amount} fee_buffer={fee_buffer})"
            )

        request_id       = secrets.token_hex(16)
        merchant_send_id = secrets.token_hex(16)
        now = datetime.now(UTC)

        attempt = self._write_ahead_transaction(
            order=order,
            reservation=reservation,
            provider=provider,
            transfer_amount=transfer_amount,
            fee_buffer=fee_buffer,
            reservation_amount=reservation_amount,
            request_id=request_id,
            merchant_send_id=merchant_send_id,
            now=now,
            recipient_uid_override=recipient_uid_override,
        )

        attempt.initiated_at = datetime.now(UTC)
        self._db.flush()

        log_event(logger, "payout_call_initiated",
            order_id=order.internal_order_id,
            attempt_id=attempt.id,
            request_id=attempt.request_id,
        )

        raw_response: dict[str, Any] | None = None
        call_exception: Exception | None = None
        try:
            body = self._build_payout_body(attempt)
            raw_response = self._get_client().initiate_payout(body)
        except Exception as exc:
            call_exception = exc

        parse_result = self._parse_initiation_outcome(raw_response, call_exception)
        reservation_fresh = self._db.get(FinancialReservation, attempt.reservation_id)
        order_fresh = self._db.scalar(
            select(Order).where(Order.internal_order_id == attempt.order_id)
        )
        self._apply_outcome(
            attempt,
            order_fresh or order,
            reservation_fresh or reservation,
            parse_result,
        )
        return attempt

    def query_attempt(self, attempt: BinancePayoutAttempt) -> PayoutParseResult:
        """Query Binance for current status using the ORIGINAL request_id."""
        now = datetime.now(UTC)
        attempt.last_queried_at     = now
        attempt.query_attempt_count += 1

        log_event(logger, "payout_reconcile_queried",
            order_id=attempt.order_id,
            attempt_id=attempt.id,
            request_id=attempt.request_id,
            query_count=attempt.query_attempt_count,
        )

        query_body = {
            "requestId":    attempt.request_id,
            "detailStatus": ["ALL"],
        }

        raw_response: dict[str, Any] | None = None
        call_exception: Exception | None = None
        try:
            raw_response = self._get_client().query_payout(query_body)
        except Exception as exc:
            call_exception = exc

        return self._parse_query_outcome(
            raw_response=raw_response,
            call_exception=call_exception,
            merchant_send_id=attempt.merchant_send_id,
            now=now,
        )

    def apply_query_result(
        self,
        attempt: BinancePayoutAttempt,
        parse_result: PayoutParseResult,
    ) -> None:
        """Apply a query result and commit."""
        order = self._db.scalar(
            select(Order).where(Order.internal_order_id == attempt.order_id)
        )
        reservation = self._db.get(FinancialReservation, attempt.reservation_id)
        if order and reservation:
            self._apply_outcome(attempt, order, reservation, parse_result)

    def admin_resolve(
        self,
        attempt_id: int,
        resolution: str,
        admin_identity: str,
        note: str = "",
    ) -> BinancePayoutAttempt:
        """Resolve a MANUAL_REVIEW_REQUIRED attempt as SUCCESS or FAILED."""
        attempt = self._db.get(BinancePayoutAttempt, attempt_id)
        if attempt is None:
            raise BinancePayoutPreflightError(
                f"BinancePayoutAttempt id={attempt_id} not found."
            )
        if attempt.system_status != _STATUS_MRR:
            raise BinancePayoutStateError(
                f"Attempt id={attempt_id} is {attempt.system_status!r}. "
                "Admin resolve only allowed from MANUAL_REVIEW_REQUIRED."
            )

        now = datetime.now(UTC)
        attempt.admin_resolved_by     = admin_identity[:255]
        attempt.admin_resolved_at     = now
        attempt.admin_resolution_note = note[:500] if note else None
        attempt.updated_at            = now

        order       = self._db.scalar(
            select(Order).where(Order.internal_order_id == attempt.order_id)
        )
        reservation = self._db.get(FinancialReservation, attempt.reservation_id)

        if resolution == "SUCCESS":
            attempt.system_status = _STATUS_SUCCESS
            attempt.confirmed_at  = now
            if order:
                order.funding_status = OrderFundingStatus.FUNDED.value
            if reservation:
                ReservationService(self._db).confirm_reservation(reservation.id)
            log_event(logger, "payout_admin_resolved_success",
                order_id=attempt.order_id,
                attempt_id=attempt.id,
                admin_id=admin_identity,
            )

        elif resolution == "FAILED":
            attempt.system_status = _STATUS_FAILED
            attempt.failed_at     = now
            if order:
                order.funding_status = OrderFundingStatus.FUNDING_FAILED.value
            if reservation:
                ReservationService(self._db).release_reservation(
                    reservation.id, reason="admin_resolved_failed"
                )
            log_event(logger, "payout_admin_resolved_failed",
                order_id=attempt.order_id,
                attempt_id=attempt.id,
                admin_id=admin_identity,
            )
        else:
            raise BinancePayoutPreflightError(
                f"Invalid resolution={resolution!r}. Must be 'SUCCESS' or 'FAILED'."
            )

        self._db.commit()
        return attempt

    def _validate_preconditions(
        self,
        order: Order,
        reservation: FinancialReservation,
        provider: "Provider",
        recipient_uid_override: str | None = None,
    ) -> None:
        if not self._settings.binance_payout_is_configured():
            raise BinancePayoutNotConfiguredError(
                "Binance payout is not configured. Ensure credentials, "
                "BINANCE_PAYOUT_ENABLED=True, and fee policy gate are set."
            )

        slug = (getattr(provider, "slug", None) or "").strip().lower()
        if slug not in BINANCE_JIT_SUPPORTED_SLUGS:
            raise BinancePayoutPreflightError(
                f"Provider slug='{slug}' not in BINANCE_JIT_SUPPORTED_SLUGS."
            )

        if not getattr(provider, "is_active", False):
            raise BinancePayoutPreflightError(f"Provider slug='{slug}' is inactive.")

        binance_uid = (recipient_uid_override or getattr(provider, "binance_uid", None) or "").strip()
        if not binance_uid:
            raise BinancePayoutPreflightError(
                f"Provider slug='{slug}' has no binance_uid configured."
            )

        if reservation.status != ReservationStatus.PENDING:
            raise BinancePayoutPreflightError(
                f"Reservation id={reservation.id} status={reservation.status!r}. "
                "Expected PENDING."
            )

        if reservation.payout_locked:
            raise BinancePayoutPreflightError(
                f"Reservation id={reservation.id} is already payout_locked."
            )

    def _compute_transfer_amount(self, order: Order) -> Decimal:
        product = order.product
        if product is None:
            raise BinancePayoutPreflightError(
                f"Order {order.internal_order_id} has no product."
            )
        raw = getattr(product, "supplier_cost", None)
        if raw is None:
            raise BinancePayoutPreflightError(
                f"Product id={product.id} has no supplier_cost."
            )
        amount = Decimal(str(raw)) * Decimal(str(order.quantity))
        if amount <= Decimal("0"):
            raise BinancePayoutPreflightError(
                f"Transfer amount is non-positive: {amount}"
            )
        return amount

    def _find_active_attempt(self, order_id: str) -> BinancePayoutAttempt | None:
        return self._db.scalar(
            select(BinancePayoutAttempt).where(
                BinancePayoutAttempt.order_id == order_id,
                BinancePayoutAttempt.system_status.in_(_NON_TERMINAL_STATUSES),
            )
        )

    def _write_ahead_transaction(
        self,
        *,
        order: Order,
        reservation: FinancialReservation,
        provider: "Provider",
        transfer_amount: Decimal,
        fee_buffer: Decimal,
        reservation_amount: Decimal,
        request_id: str,
        merchant_send_id: str,
        now: datetime,
        recipient_uid_override: str | None = None,
    ) -> BinancePayoutAttempt:
        """Write-ahead transaction: lock, set payout_locked, INSERT attempt, COMMIT."""
        locked_order = self._db.scalar(
            select(Order).where(Order.id == order.id).with_for_update()
        )
        if locked_order is None:
            raise BinancePayoutPreflightError(f"Order id={order.id} not found under lock.")
        if locked_order.funding_status not in (
            OrderFundingStatus.RESERVED.value,
            OrderFundingStatus.FUNDING_PENDING.value,
        ):
            raise BinancePayoutPreflightError(
                f"Order {order.internal_order_id} funding_status="
                f"{locked_order.funding_status!r} is not RESERVED or FUNDING_PENDING."
            )

        locked_res = self._db.scalar(
            select(FinancialReservation)
            .where(FinancialReservation.id == reservation.id)
            .with_for_update()
        )
        if locked_res is None:
            raise BinancePayoutPreflightError(
                f"Reservation id={reservation.id} not found under lock."
            )
        if locked_res.status != ReservationStatus.PENDING:
            raise BinancePayoutPreflightError(
                f"Reservation id={reservation.id} is {locked_res.status!r} under lock."
            )
        if locked_res.payout_locked:
            raise BinancePayoutPreflightError(
                f"Reservation id={reservation.id} is payout_locked under lock."
            )

        existing = self._find_active_attempt(order.internal_order_id)
        if existing is not None:
            self._db.rollback()
            return existing

        binance_uid = (
            recipient_uid_override
            or getattr(provider, "binance_uid", None)
            or ""
        ).strip()
        locked_res.payout_locked = True

        attempt = BinancePayoutAttempt(
            order_id=order.internal_order_id,
            reservation_id=locked_res.id,
            provider_id=provider.id,
            recipient_uid=binance_uid,
            receive_type="BINANCE_ID",
            transfer_method="FUNDING_WALLET",
            currency="USDT",
            transfer_amount_usdt=transfer_amount,
            fee_buffer_usdt=fee_buffer,
            reservation_amount_usdt=reservation_amount,
            fee_estimate_usdt=fee_buffer,
            request_id=request_id,
            merchant_send_id=merchant_send_id,
            batch_name=f"SZ-{order.internal_order_id}"[:32],
            remark=f"JIT order {order.internal_order_id}"[:128],
            system_status=_STATUS_PENDING,
            created_at=now,
            updated_at=now,
        )
        self._db.add(attempt)
        locked_order.funding_status = OrderFundingStatus.FUNDING_PENDING.value
        self._db.commit()

        log_event(logger, "payout_attempt_created",
            order_id=order.internal_order_id,
            attempt_id=attempt.id,
            request_id=attempt.request_id,
            provider_id=provider.id,
            amount_usdt=str(transfer_amount),
        )
        log_event(logger, "reservation_payout_locked",
            order_id=order.internal_order_id,
            reservation_id=locked_res.id,
        )
        return attempt

    def _build_payout_body(self, attempt: BinancePayoutAttempt) -> dict[str, Any]:
        """Build payout transfer request body per verified Binance Pay API contract."""
        return {
            "requestId":   attempt.request_id,
            "batchName":   attempt.batch_name,
            "currency":    "USDT",
            "totalAmount": str(attempt.transfer_amount_usdt.quantize(Decimal("0.01"))),
            "totalNumber": 1,
            "transferDetailList": [
                {
                    "merchantSendId": attempt.merchant_send_id,
                    "receiveType":    "BINANCE_ID",
                    "receiver":       attempt.recipient_uid,
                    "transferMethod": "FUNDING_WALLET",
                    "transferAmount": str(
                        attempt.transfer_amount_usdt.quantize(Decimal("0.01"))
                    ),
                    "remark": attempt.remark or "",
                }
            ],
        }

    def _parse_initiation_outcome(
        self,
        raw_response: dict[str, Any] | None,
        call_exception: Exception | None,
    ) -> PayoutParseResult:
        """Parse initiation response. ACCEPTED -> stay PENDING, not SUCCESS."""
        now = datetime.now(UTC)

        if call_exception is not None:
            error_cls = type(call_exception).__name__
            safe_msg  = getattr(call_exception, "safe_message", str(call_exception)[:200])
            error_cd  = getattr(call_exception, "error_code", None)
            if isinstance(call_exception, BinancePayAuthError):
                return PayoutParseResult(
                    system_status=_STATUS_FAILED,
                    failed_at=now,
                    error_code=error_cd or "AUTH_ERROR",
                    error_message=f"Auth failure during initiation ({error_cls})",
                )
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                error_code=error_cd or error_cls,
                error_message=f"Network error during initiation ({error_cls}): {safe_msg}",
            )

        if raw_response is None:
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                error_message="Empty response during initiation",
            )

        outer_status = str(raw_response.get("status", "")).upper()
        outer_code   = str(raw_response.get("code",   ""))

        if outer_status != "SUCCESS":
            if outer_code in {"400002", "400003", "400004", "400203"}:
                return PayoutParseResult(
                    system_status=_STATUS_FAILED,
                    failed_at=now,
                    error_code=outer_code,
                    error_message=f"Auth error during initiation (code={outer_code})",
                )
            return PayoutParseResult(
                system_status=_STATUS_FAILED,
                failed_at=now,
                error_code=outer_code or "INITIATION_FAILED",
                error_message=(
                    f"Binance rejected payout initiation "
                    f"(status={outer_status}, code={outer_code})"
                ),
            )

        data         = raw_response.get("data") or {}
        inner_status = str(data.get("status", "")).upper()

        init_order_id: str | None = None
        items = data.get("transferDetailList") or []
        if items and isinstance(items, list):
            it = items[0]
            raw_oid = it.get("orderId") or it.get("transferId")
            if raw_oid is not None:
                init_order_id = str(raw_oid).strip()
        elif data.get("orderId"):
            init_order_id = str(data.get("orderId")).strip()

        return PayoutParseResult(
            system_status=_STATUS_PENDING,
            batch_status=inner_status or _BATCH_ACCEPTED,
            accepted_at=now if inner_status == _BATCH_ACCEPTED else None,
            binance_order_id=init_order_id,
        )

    def _parse_query_outcome(
        self,
        raw_response: dict[str, Any] | None,
        call_exception: Exception | None,
        merchant_send_id: str,
        now: datetime,
    ) -> PayoutParseResult:
        """Parse payout/query response."""
        if call_exception is not None:
            error_cls = type(call_exception).__name__
            safe_msg  = getattr(call_exception, "safe_message", str(call_exception)[:200])
            error_cd  = getattr(call_exception, "error_code", None)
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                error_code=error_cd or error_cls,
                error_message=f"Query network error ({error_cls}): {safe_msg}",
            )

        if raw_response is None:
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                error_message="Empty response from payout/query",
            )

        outer_status = str(raw_response.get("status", "")).upper()
        outer_code   = str(raw_response.get("code",   ""))

        if outer_status != "SUCCESS":
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                error_code=outer_code or "QUERY_FAIL",
                error_message=(
                    f"Query returned FAIL (code={outer_code}) - treating as UNKNOWN"
                ),
            )

        data         = raw_response.get("data") or {}
        batch_status = str(data.get("batchStatus", "")).upper()

        if batch_status in (_BATCH_ACCEPTED, _BATCH_PROCESSING):
            return PayoutParseResult(
                system_status=_STATUS_PENDING, batch_status=batch_status
            )

        if batch_status == _BATCH_CANCELED:
            return PayoutParseResult(
                system_status=_STATUS_MRR,
                batch_status=_BATCH_CANCELED,
                error_message=(
                    "Binance CANCELED - financial outcome unknown; admin review required"
                ),
            )

        if batch_status in (_BATCH_SUCCESS, _BATCH_FAILED, _BATCH_PART_SUCCESS):
            return self._resolve_item(data, merchant_send_id, batch_status, now)

        return PayoutParseResult(
            system_status=_STATUS_UNKNOWN,
            batch_status=batch_status,
            error_message=f"Unrecognized batchStatus={batch_status!r}",
        )

    def _resolve_item(
        self,
        data: dict,
        merchant_send_id: str,
        batch_status: str,
        now: datetime,
    ) -> PayoutParseResult:
        """Find our item in transferDetailList and parse item-level status."""
        items = data.get("transferDetailList") or []
        item  = next(
            (i for i in items if i.get("merchantSendId") == merchant_send_id),
            None,
        )
        if item is None:
            return PayoutParseResult(
                system_status=_STATUS_UNKNOWN,
                batch_status=batch_status,
                error_message=f"Item not found in batchStatus={batch_status}",
            )

        item_status = str(item.get("status", "")).upper()

        raw_order_id = item.get("orderId") or item.get("transferId")
        binance_order_id = str(raw_order_id).strip() if raw_order_id is not None else None

        if item_status == _ITEM_SUCCESS:
            actual_fee: Decimal | None = None
            raw_fee = item.get("payoutFee")
            if raw_fee is not None:
                try:
                    actual_fee = Decimal(str(raw_fee))
                except Exception:
                    pass
            return PayoutParseResult(
                system_status=_STATUS_SUCCESS,
                batch_status=batch_status,
                item_status=item_status,
                confirmed_at=now,
                actual_fee_usdt=actual_fee,
                binance_order_id=binance_order_id,
            )

        if item_status == _ITEM_FAIL:
            return PayoutParseResult(
                system_status=_STATUS_FAILED,
                batch_status=batch_status,
                item_status=item_status,
                failed_at=now,
                error_message=f"Item FAIL (batchStatus={batch_status})",
            )

        if item_status == _ITEM_AWAITING_RECEIPT:
            return PayoutParseResult(
                system_status=_STATUS_PENDING,
                batch_status=batch_status,
                item_status=item_status,
            )

        if item_status == _ITEM_REFUNDED:
            return PayoutParseResult(
                system_status=_STATUS_MRR,
                batch_status=batch_status,
                item_status=item_status,
                error_message="Item REFUNDED - funds returned; admin review required",
            )

        return PayoutParseResult(
            system_status=_STATUS_UNKNOWN,
            batch_status=batch_status,
            item_status=item_status,
            error_message=f"Unrecognized item status={item_status!r}",
        )

    def _apply_outcome(
        self,
        attempt: BinancePayoutAttempt,
        order: Order,
        reservation: FinancialReservation,
        result: PayoutParseResult,
    ) -> None:
        """Apply parsed outcome to DB and commit."""
        now = datetime.now(UTC)
        new_status = result.system_status

        if attempt.system_status in _TERMINAL_STATUSES:
            if attempt.system_status != new_status:
                raise BinancePayoutStateError(
                    f"Attempt id={attempt.id} is terminal ({attempt.system_status!r}). "
                    f"Cannot transition to {new_status!r}."
                )
            return

        attempt.system_status = new_status
        attempt.updated_at    = now
        if result.batch_status:
            attempt.binance_batch_status = result.batch_status
        if result.item_status:
            attempt.binance_item_status = result.item_status
        if result.accepted_at:
            attempt.accepted_at = result.accepted_at
        if result.confirmed_at:
            attempt.confirmed_at = result.confirmed_at
        if result.failed_at:
            attempt.failed_at = result.failed_at
        if result.binance_order_id and not attempt.binance_order_id:
            attempt.binance_order_id = result.binance_order_id
        if result.actual_fee_usdt is not None:
            attempt.actual_fee_usdt    = result.actual_fee_usdt
            attempt.total_debited_usdt = (
                attempt.transfer_amount_usdt + result.actual_fee_usdt
            )
            if result.actual_fee_usdt > attempt.fee_buffer_usdt:
                log_event(logger, "payout_fee_exceeded_buffer",
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    fee_usdt=str(result.actual_fee_usdt),
                    buffer_usdt=str(attempt.fee_buffer_usdt),
                    excess_usdt=str(result.actual_fee_usdt - attempt.fee_buffer_usdt),
                )
        if result.error_code:
            attempt.error_code    = result.error_code[:50]
        if result.error_message:
            attempt.error_message = result.error_message[:500]

        _funding_map = {
            _STATUS_PENDING:      OrderFundingStatus.FUNDING_PENDING.value,
            _STATUS_UNKNOWN:      OrderFundingStatus.FUNDING_UNKNOWN.value,
            _STATUS_PART_SUCCESS: OrderFundingStatus.FUNDING_UNKNOWN.value,
            _STATUS_MRR:          OrderFundingStatus.FUNDING_MANUAL_REVIEW.value,
            _STATUS_SUCCESS:      OrderFundingStatus.FUNDED.value,
            _STATUS_FAILED:       OrderFundingStatus.FUNDING_FAILED.value,
        }
        order.funding_status = _funding_map.get(
            new_status, OrderFundingStatus.FUNDING_UNKNOWN.value
        )

        svc = ReservationService(self._db)
        try:
            if new_status == _STATUS_SUCCESS:
                svc.confirm_reservation(reservation.id)
                log_event(logger, "payout_success",
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    request_id=attempt.request_id,
                    transfer_amount=str(attempt.transfer_amount_usdt),
                    actual_fee=str(result.actual_fee_usdt),
                )
                log_event(logger, "reservation_confirmed",
                    order_id=attempt.order_id,
                    reservation_id=reservation.id,
                )
            elif new_status == _STATUS_FAILED:
                svc.release_reservation(reservation.id, reason="jit_payout_failed")
                log_event(logger, "payout_failed",
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    request_id=attempt.request_id,
                    error_code=attempt.error_code,
                )
                log_event(logger, "reservation_released",
                    order_id=attempt.order_id,
                    reservation_id=reservation.id,
                    reason="jit_payout_failed",
                )
            elif new_status == _STATUS_MRR:
                log_event(logger, "payout_manual_review_required",
                    order_id=attempt.order_id,
                    attempt_id=attempt.id,
                    request_id=attempt.request_id,
                    query_count=attempt.query_attempt_count,
                )
        except ReservationError as exc:
            logger.error(
                "payout_reservation_action_failed attempt_id=%s status=%s exc=%s",
                attempt.id, new_status, str(exc),
            )
            raise

        self._db.commit()

