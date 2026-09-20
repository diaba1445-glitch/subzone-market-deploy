"""app/services/reservation_service.py

Phase 2 -- Financial Reservation Ledger

Provides atomic creation, idempotent retry, explicit release, TTL expiry,
and accounting for JIT financial reservations against the shared Binance
USDT pool.

Design principles
-----------------
1. Atomicity via SELECT FOR UPDATE.
   Before any capacity decision, we acquire an exclusive row lock on
   ``jit_funding_lock`` (id=1).  This serializes ALL concurrent reservation
   attempts globally, eliminating the TOCTOU race between
   "read active sum" and "insert reservation".

2. USDT only.
   Phase 1-6 restriction.  ``create_reservation`` rejects any other currency.

3. No Binance API calls.
   The caller supplies ``verified_capital_usdt`` (a verified balance
   snapshot).  This service does not fetch a Binance balance itself.
   Phase 4 will add ``BinanceBalanceService``; Phase 6 will wire it here.

4. Idempotency via UNIQUE constraint on ``idempotency_key``.
   A retry of the same checkout hits the UNIQUE constraint and the
   service returns the existing reservation instead of raising.

5. Double-belt TTL exclusion.
   Active reservations = status IN ('PENDING', 'CONFIRMED') AND expires_at > NOW().
   Even if the background expiry sweep has not yet run, expired reservations
   are excluded from accounting automatically.

6. No changes to orders, payments, or fulfillment.
   This service is completely standalone in Phase 2.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import FinancialReservation, JitFundingLock
from app.state_machine import ReservationStatus

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RESERVATION_TTL_MINUTES: int = 20
"""Agreed Phase 2 reservation TTL (20 minutes)."""

SUPPORTED_CURRENCIES: frozenset[str] = frozenset({"USDT"})
"""Phase 1-6: USDT only.  Do not extend without a design review."""

_ACTIVE_STATUSES: tuple[str, ...] = (
    ReservationStatus.PENDING,
    ReservationStatus.CONFIRMED,
)
"""Statuses that count against the shared pool."""


# ---------------------------------------------------------------------------
# Result / Error types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReservationResult:
    """Returned by ``create_reservation``."""

    success: bool
    reservation: Optional[FinancialReservation]
    reason: str = ""
    # True when the caller received back an EXISTING reservation (idempotent retry)
    is_existing: bool = False


class ReservationError(Exception):
    """Raised for unrecoverable reservation errors (invalid input, missing lock row)."""


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ReservationService:
    """Atomic financial reservation service for the BINANCE_JIT pool.

    Usage (Phase 2 -- standalone, not yet wired to checkout):

        svc = ReservationService(db)
        result = svc.create_reservation(
            idempotency_key="order:SUBZ-abc123:jit_funding",
            order_id="SUBZ-abc123",
            provider_id=3,
            product_id=42,
            amount_usdt=Decimal("15.00"),
            verified_capital_usdt=Decimal("100.00"),
        )
        if result.success:
            reservation = result.reservation
        else:
            print(result.reason)
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_reservation(
        self,
        *,
        idempotency_key: str,
        order_id: str,
        provider_id: int,
        product_id: int,
        amount_usdt: Decimal,
        verified_capital_usdt: Decimal,
        currency: str = "USDT",
    ) -> ReservationResult:
        """Atomically reserve ``amount_usdt`` from the shared JIT pool.

        Parameters
        ----------
        idempotency_key:
            Caller-supplied unique key.  Convention: ``"order:{order_id}:jit_funding"``.
            DB UNIQUE constraint guarantees at-most-one reservation per key.
        order_id:
            The ``internal_order_id`` of the order being funded.
        provider_id / product_id:
            FK references for the reservation.
        amount_usdt:
            USDT amount to reserve.  Must be > 0.
        verified_capital_usdt:
            Verified Binance balance supplied by the caller.  UNKNOWN balance
            must NEVER be passed as 0 or as a large number; callers must
            fail-closed when balance is unknown.
        currency:
            Must be ``"USDT"`` in Phase 1-6.

        Returns
        -------
        ReservationResult
            success=True with the reservation on success.
            success=False with a reason when capacity is insufficient or
            input is invalid.
            is_existing=True when returning an existing active reservation
            for the same idempotency_key (idempotent retry).
        """
        # Input validation
        validation_error = self._validate_inputs(
            idempotency_key=idempotency_key,
            order_id=order_id,
            provider_id=provider_id,
            product_id=product_id,
            amount_usdt=amount_usdt,
            verified_capital_usdt=verified_capital_usdt,
            currency=currency,
        )
        if validation_error:
            return ReservationResult(success=False, reservation=None, reason=validation_error)

        # Fast idempotency check BEFORE acquiring lock (avoids lock contention on retries)
        existing = self._find_active_reservation_by_key(idempotency_key)
        if existing is not None:
            return ReservationResult(
                success=True, reservation=existing,
                is_existing=True, reason="existing_reservation_returned",
            )

        # Acquire serialization lock (SELECT FOR UPDATE on singleton row)
        lock_row = self._acquire_lock()

        # Re-check idempotency INSIDE the lock (concurrent transaction may have
        # just committed the same key between our pre-check and lock acquisition)
        existing = self._find_active_reservation_by_key(idempotency_key)
        if existing is not None:
            return ReservationResult(
                success=True, reservation=existing,
                is_existing=True, reason="existing_reservation_returned",
            )

        # Accounting check (while holding the lock -- atomic with the insert below)
        now = datetime.now(UTC)
        active_sum = self._get_active_reserved_usdt(now)
        available = verified_capital_usdt - active_sum

        if available < amount_usdt:
            return ReservationResult(
                success=False,
                reservation=None,
                reason=(
                    f"Insufficient JIT capacity: "
                    f"verified_capital={verified_capital_usdt} USDT, "
                    f"active_reservations={active_sum} USDT, "
                    f"available={available} USDT, "
                    f"requested={amount_usdt} USDT"
                ),
            )

        # Insert reservation
        expires_at = now + timedelta(minutes=RESERVATION_TTL_MINUTES)
        reservation = FinancialReservation(
            idempotency_key=idempotency_key,
            order_id=order_id,
            provider_id=provider_id,
            product_id=product_id,
            amount_usdt=amount_usdt,
            currency=currency,
            funding_mode="BINANCE_JIT",
            status=ReservationStatus.PENDING,
            expires_at=expires_at,
            created_at=now,
        )
        self._db.add(reservation)

        # Increment the lock counter (diagnostic -- not required for correctness)
        lock_row.reservation_count += 1
        lock_row.updated_at = now

        try:
            self._db.flush()
        except IntegrityError:
            # Race on idempotency_key UNIQUE constraint: a concurrent transaction
            # committed the same key between our inner check and our insert.
            self._db.rollback()
            self._db.begin()
            existing = self._find_active_reservation_by_key(idempotency_key)
            if existing is not None:
                return ReservationResult(
                    success=True, reservation=existing,
                    is_existing=True, reason="existing_reservation_returned",
                )
            raise  # Should never reach here; re-raise for visibility

        return ReservationResult(success=True, reservation=reservation)

    def release_reservation(
        self,
        reservation_id: int,
        reason: str = "released",
    ) -> FinancialReservation:
        """Explicitly release a reservation so it no longer consumes pool capacity.

        Idempotent: releasing an already-RELEASED or EXPIRED reservation is safe.
        """
        now = datetime.now(UTC)
        reservation = self._db.get(FinancialReservation, reservation_id)
        if reservation is None:
            raise ReservationError(f"FinancialReservation id={reservation_id} not found")

        if reservation.status in (ReservationStatus.RELEASED, ReservationStatus.EXPIRED):
            return reservation  # already terminal -- idempotent no-op

        reservation.status = ReservationStatus.RELEASED
        reservation.released_at = now
        reservation.release_reason = reason
        self._db.flush()
        return reservation

    def confirm_reservation(
        self,
        reservation_id: int,
    ) -> FinancialReservation:
        """Mark a PENDING reservation as CONFIRMED (Binance payout succeeded).

        Called by Phase 6 after a successful Binance payout.
        A CONFIRMED reservation still consumes pool capacity until released.

        Idempotent: confirming an already-CONFIRMED reservation is safe.
        """
        now = datetime.now(UTC)
        reservation = self._db.get(FinancialReservation, reservation_id)
        if reservation is None:
            raise ReservationError(f"FinancialReservation id={reservation_id} not found")

        if reservation.status == ReservationStatus.CONFIRMED:
            return reservation  # idempotent

        if reservation.status != ReservationStatus.PENDING:
            raise ReservationError(
                f"Cannot confirm reservation id={reservation_id}: "
                f"status={reservation.status!r}, expected PENDING"
            )

        reservation.status = ReservationStatus.CONFIRMED
        reservation.confirmed_at = now
        self._db.flush()
        return reservation

    def expire_stale_reservations(self) -> int:
        """Sweep: mark all past-TTL PENDING reservations as EXPIRED.

        This is a best-effort audit trail operation.  The accounting query
        already excludes past-``expires_at`` reservations regardless of status,
        so this sweep is NOT required for correctness.  It improves observability.

        Returns
        -------
        int
            Number of reservations marked EXPIRED.
        """
        now = datetime.now(UTC)
        stale = self._db.scalars(
            select(FinancialReservation).where(
                FinancialReservation.status == ReservationStatus.PENDING,
                FinancialReservation.expires_at <= now,
                # Phase 5: never sweep payout-locked reservations.
                # payout_locked=True means a BinancePayoutAttempt owns this row.
                # TTL sweep must not expire it — the payout service manages lifecycle.
                FinancialReservation.payout_locked == False,    # noqa: E712
            )
        ).all()

        for r in stale:
            r.status = ReservationStatus.EXPIRED
            r.release_reason = "ttl_expired"
            r.released_at = now

        if stale:
            self._db.flush()

        return len(stale)

    def get_active_reserved_usdt(self, at_time: datetime | None = None) -> Decimal:
        """Return the total USDT currently reserved (public accounting view).

        Includes PENDING and CONFIRMED reservations that have not yet expired.
        Excludes RELEASED, EXPIRED, and past-TTL regardless of status.
        """
        return self._get_active_reserved_usdt(at_time or datetime.now(UTC))

    def get_reservation(self, reservation_id: int) -> FinancialReservation | None:
        """Retrieve a reservation by PK."""
        return self._db.get(FinancialReservation, reservation_id)

    def get_reservation_by_idempotency_key(
        self, idempotency_key: str
    ) -> FinancialReservation | None:
        """Retrieve a reservation by its idempotency key."""
        return self._db.scalar(
            select(FinancialReservation).where(
                FinancialReservation.idempotency_key == idempotency_key
            )
        )

    def get_reservations_for_order(self, order_id: str) -> list[FinancialReservation]:
        """Return all reservations for a given order_id."""
        return list(
            self._db.scalars(
                select(FinancialReservation).where(
                    FinancialReservation.order_id == order_id
                )
            )
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _acquire_lock(self) -> JitFundingLock:
        """SELECT the singleton JitFundingLock row FOR UPDATE.

        On PostgreSQL, blocks all concurrent reservation transactions until
        this transaction commits or rolls back.

        On SQLite (CI), ``with_for_update()`` is silently ignored.
        """
        lock_row = self._db.scalar(
            select(JitFundingLock)
            .where(JitFundingLock.id == JitFundingLock.SINGLETON_ID)
            .with_for_update()
        )
        if lock_row is None:
            raise ReservationError(
                "JitFundingLock singleton row (id=1) is missing. "
                "Ensure migration 0043_financial_reservations has been applied."
            )
        return lock_row

    def _get_active_reserved_usdt(self, now: datetime) -> Decimal:
        """Sum of USDT held by active reservations.

        Phase 5 update: includes payout_locked=True rows regardless of expires_at.
        A payout-locked reservation is owned by an active BinancePayoutAttempt
        and MUST remain in the pool until the payout resolves (SUCCESS/FAILED).

        Without payout_locked, a reservation whose TTL expires mid-payout would
        silently drop out of the pool sum, creating a double-spend window.
        """
        result = self._db.scalar(
            select(func.coalesce(func.sum(FinancialReservation.amount_usdt), Decimal("0")))
            .where(
                FinancialReservation.status.in_(_ACTIVE_STATUSES),
                or_(
                    FinancialReservation.expires_at > now,         # within TTL
                    FinancialReservation.payout_locked == True,    # noqa: E712 — payout owns lifecycle
                ),
            )
        )
        return Decimal(str(result)) if result is not None else Decimal("0")

    def _find_active_reservation_by_key(
        self, idempotency_key: str
    ) -> FinancialReservation | None:
        """Return an existing PENDING or CONFIRMED reservation for the given key."""
        return self._db.scalar(
            select(FinancialReservation).where(
                FinancialReservation.idempotency_key == idempotency_key,
                FinancialReservation.status.in_(_ACTIVE_STATUSES),
            )
        )

    @staticmethod
    def _validate_inputs(
        *,
        idempotency_key: str,
        order_id: str,
        provider_id: int,
        product_id: int,
        amount_usdt: Decimal,
        verified_capital_usdt: Decimal,
        currency: str,
    ) -> str:
        """Return a non-empty error string if any input is invalid, else empty string."""
        if not idempotency_key or not idempotency_key.strip():
            return "idempotency_key must be a non-empty string"
        if not order_id or not order_id.strip():
            return "order_id must be a non-empty string"
        if not isinstance(provider_id, int) or provider_id <= 0:
            return "provider_id must be a positive integer"
        if not isinstance(product_id, int) or product_id <= 0:
            return "product_id must be a positive integer"
        if currency not in SUPPORTED_CURRENCIES:
            return (
                f"Unsupported currency {currency!r}. "
                f"Phase 1-6 supports only: {sorted(SUPPORTED_CURRENCIES)}"
            )
        if amount_usdt <= Decimal("0"):
            return f"amount_usdt must be > 0; got {amount_usdt}"
        if verified_capital_usdt < Decimal("0"):
            return (
                f"verified_capital_usdt must be >= 0; got {verified_capital_usdt}. "
                "Do NOT pass 0 as a substitute for UNKNOWN balance -- "
                "callers must fail-closed on unknown balance."
            )
        return ""
