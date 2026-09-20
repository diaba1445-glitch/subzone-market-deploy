"""app/services/binance_balance.py — Binance Pay Balance Service.

Phase 4: Real Binance balance verification for BINANCE_JIT financial capacity.

## Responsibilities

  1. Call the Binance Pay API via BinancePayClient.
  2. Validate the response and extract a verified USDT balance.
  3. Cache the result with a 30-second TTL (configurable).
  4. Protect against concurrent stampede — one refresh per time window.
  5. Persist every API call result to binance_balance_snapshots (audit).
  6. Expose a BinanceBalanceSnapshot domain object to callers.
  7. Provide the financial capacity formula:
       Available = max(0, balance - active_reservations - safety_reserve)
       Capacity  = floor(Available / cost_per_unit)

## Cache policy

  0–30s : Cached snapshot is reusable for all reads.
  >30s  : Attempt a refresh before serving.
  >60s  : Snapshot is STALE. For live=True reads, treat as untrusted.
          For live=False (catalog) reads, return stale snapshot with
          is_fresh=False and is_trusted=False so callers fail-closed.

## Stampede protection

  A threading.Lock guards the refresh path. If multiple threads arrive
  simultaneously, only one performs the Binance API call; others wait
  and receive the shared result.

## Security

  - API key and secret are accessed only from Settings at call time.
  - Credentials are NEVER logged, persisted, or returned.
  - BinancePayClient sanitizes all error messages before raising.
  - Persisted error_message is the exception's safe_message (no credentials).

## Trust semantics

  is_trusted = True:
    The most-recent balance was obtained from a successful Binance API call
    AND the snapshot is within the configured freshness window.

  is_trusted = False:
    Either the API call failed (auth, timeout, rate limit, malformed response)
    OR the snapshot is older than the stale threshold (for live=True reads).

  is_fresh = True:
    Snapshot age <= cache_ttl_seconds.

  is_fresh = False:
    Snapshot age > cache_ttl_seconds (but may still be within stale threshold).

  Successful zero balance:
    trusted=True, balance_usdt=Decimal("0")
    This is NOT an outage — the funding wallet is genuinely empty.

  API failure:
    trusted=False, balance_usdt=None
    MUST NOT be treated as a zero balance.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_DOWN
from typing import TYPE_CHECKING

from ..integrations.binance.client import BinancePayClient
from ..integrations.binance.exceptions import BinancePayError
from ..models import BinanceBalanceSnapshot

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from ..config import Settings
    from .reservation_service import ReservationService
    from .provider_funding_settings_service import ProviderFundingSettingsService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Domain snapshot (in-memory and returned to callers)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BinanceSnapshot:
    """Authoritative in-memory Binance balance snapshot.

    Returned by BinanceBalanceService.get_balance().

    Attributes:
        balance_usdt:   Verified USDT balance. None if untrusted/unavailable.
        wallet_type:    Wallet type queried (e.g. "FUNDING_WALLET").
        currency:       Currency queried (e.g. "USDT").
        verified_at:    Timestamp of the successful API call. None on failure.
        is_trusted:     True = API succeeded + snapshot is within stale threshold.
        is_fresh:       True = snapshot is within cache TTL window.
        error_code:     Sanitized error code on failure, else None.
        error_message:  Sanitized error description on failure, else None.
    """

    balance_usdt: Decimal | None
    wallet_type: str
    currency: str
    verified_at: datetime | None
    is_trusted: bool
    is_fresh: bool
    error_code: str | None
    error_message: str | None

    @property
    def safe_balance(self) -> Decimal:
        """Return verified balance, or Decimal('0') if untrusted.

        Callers using this property MUST check is_trusted separately
        to distinguish a genuine verified zero from an API failure.
        """
        return self.balance_usdt if self.balance_usdt is not None else Decimal("0")


# ---------------------------------------------------------------------------
# Internal cache state (module-level — shared across all service instances)
# ---------------------------------------------------------------------------

_cache_lock = threading.Lock()

# The last known good snapshot (may be stale)
_cached_snapshot: BinanceSnapshot | None = None
# Timestamp of the last refresh attempt (success or failure)
_last_refresh_at: datetime | None = None


def _reset_cache() -> None:
    """Reset the module-level cache. Used by tests only."""
    global _cached_snapshot, _last_refresh_at
    with _cache_lock:
        _cached_snapshot = None
        _last_refresh_at = None


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class BinanceBalanceService:
    """Binance Pay balance verification service.

    Implements cache, stampede protection, persistence, and fail-closed
    behavior for BINANCE_JIT financial capacity calculations.

    Usage:
        svc = BinanceBalanceService(db, settings)
        snapshot = svc.get_balance(live=False)       # catalog read
        snapshot = svc.get_balance(live=True)        # checkout preflight

        capacity = svc.get_financial_capacity(
            supplier_cost_usdt=Decimal("15.00"),
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
            live=True,
        )
    """

    def __init__(self, db: "Session", settings: "Settings") -> None:
        self._db = db
        self._settings = settings
        self._client = BinancePayClient(settings)

    # ------------------------------------------------------------------
    # Public: balance read
    # ------------------------------------------------------------------

    def get_balance(self, *, live: bool = False) -> BinanceSnapshot:
        """Return a verified Binance USDT balance snapshot.

        Args:
            live: If True, require a fresh snapshot (within stale_seconds).
                  If the cache is stale and refresh fails, fail-closed.
                  If False, return the cached snapshot if within TTL.

        Returns:
            BinanceSnapshot — always returns an object (never raises).
            Callers must check is_trusted before using balance_usdt.
        """
        now = datetime.now(UTC)
        ttl = timedelta(seconds=self._settings.binance_balance_cache_ttl_seconds)
        stale_threshold = timedelta(seconds=self._settings.binance_balance_stale_seconds)

        with _cache_lock:
            cached = _cached_snapshot
            last_refresh = _last_refresh_at

        # Determine if we need a refresh
        needs_refresh = True
        if cached is not None and last_refresh is not None:
            age = now - last_refresh
            if age <= ttl:
                # Within TTL — serve from cache
                needs_refresh = False

        if needs_refresh:
            fresh = self._refresh(now)
            if fresh is not None:
                snapshot = fresh
            else:
                # Refresh failed; fall back to cached value with updated freshness
                snapshot = self._build_failure_snapshot(
                    error_code="REFRESH_FAILED",
                    error_message="Binance balance refresh failed; no valid cache available",
                    now=now,
                )
                # If we have a cached value, use it with appropriate trust state
                with _cache_lock:
                    if _cached_snapshot is not None:
                        cached_copy = _cached_snapshot
                        refresh_time = _last_refresh_at or now
                        age = now - refresh_time
                        within_stale = age <= stale_threshold
                        # For live reads: stale cache is untrusted
                        is_trusted = within_stale and cached_copy.is_trusted and not live
                        snapshot = BinanceSnapshot(
                            balance_usdt=cached_copy.balance_usdt,
                            wallet_type=cached_copy.wallet_type,
                            currency=cached_copy.currency,
                            verified_at=cached_copy.verified_at,
                            is_trusted=is_trusted,
                            is_fresh=False,
                            error_code=cached_copy.error_code if not is_trusted else None,
                            error_message=(
                                "Stale balance used (refresh failed)" if not is_trusted else None
                            ),
                        )
        else:
            # Serve from cache — determine freshness and trust
            with _cache_lock:
                cached_copy = _cached_snapshot
                refresh_time = _last_refresh_at or now

            age = now - refresh_time
            within_stale = age <= stale_threshold
            is_fresh = age <= ttl

            if cached_copy is None:
                snapshot = self._build_failure_snapshot(
                    error_code="NO_CACHE",
                    error_message="No Binance balance available",
                    now=now,
                )
            else:
                # For live reads, stale cache is untrusted
                effective_trust = cached_copy.is_trusted and (
                    within_stale or not live
                )
                snapshot = BinanceSnapshot(
                    balance_usdt=cached_copy.balance_usdt,
                    wallet_type=cached_copy.wallet_type,
                    currency=cached_copy.currency,
                    verified_at=cached_copy.verified_at,
                    is_trusted=effective_trust,
                    is_fresh=is_fresh,
                    error_code=None if effective_trust else "STALE",
                    error_message=(
                        None if effective_trust
                        else "Binance balance is stale; live decisions require a fresh read"
                    ),
                )

        return snapshot

    # ------------------------------------------------------------------
    # Public: financial capacity
    # ------------------------------------------------------------------

    def get_financial_capacity(
        self,
        *,
        supplier_cost_usdt: Decimal,
        reservation_svc: "ReservationService",
        settings_svc: "ProviderFundingSettingsService",
        live: bool = False,
    ) -> "FinancialCapacityResult":
        """Compute available JIT financial capacity.

        Formula:
            available = max(0, balance - active_reservations - safety_reserve)
            capacity  = floor(available / supplier_cost_usdt)

        Args:
            supplier_cost_usdt: USDT cost of one unit from the supplier.
            reservation_svc:    Phase 2 ReservationService for active reserved sum.
            settings_svc:       For safety reserve from ProviderFundingSettings.
            live:               If True, require a fresh trusted balance.

        Returns:
            FinancialCapacityResult with capacity, trust, and diagnostics.
        """
        snapshot = self.get_balance(live=live)

        if not snapshot.is_trusted or snapshot.balance_usdt is None:
            return FinancialCapacityResult(
                available_usdt=Decimal("0"),
                balance_usdt=None,
                active_reservations_usdt=Decimal("0"),
                safety_reserve_usdt=Decimal("0"),
                capacity=0,
                is_trusted=False,
                reason=snapshot.error_message or "Binance balance unavailable or untrusted",
            )

        # Read active reservations (Phase 2 — no new reservations created here)
        active_reserved = reservation_svc.get_active_reserved_usdt()

        # Read safety reserve (DB singleton → env fallback)
        effective_settings = settings_svc.get_effective(self._settings)
        safety_reserve = effective_settings.binance_safety_reserve_usdt

        # Available capital (clamped to zero — never negative)
        available = max(
            Decimal("0"),
            snapshot.balance_usdt - active_reserved - safety_reserve,
        )

        # Financial capacity: floor(available / cost)
        if supplier_cost_usdt <= Decimal("0"):
            capacity = 0
        else:
            capacity = int((available / supplier_cost_usdt).to_integral_value(rounding=ROUND_DOWN))

        return FinancialCapacityResult(
            available_usdt=available,
            balance_usdt=snapshot.balance_usdt,
            active_reservations_usdt=active_reserved,
            safety_reserve_usdt=safety_reserve,
            capacity=capacity,
            is_trusted=True,
            reason=(
                f"Balance verified; capacity={capacity} units "
                f"(available={available} USDT)"
            ),
        )

    # ------------------------------------------------------------------
    # Private: refresh
    # ------------------------------------------------------------------

    def _refresh(self, now: datetime) -> BinanceSnapshot | None:
        """Attempt to refresh the Binance balance.

        Acquires the module-level lock to prevent stampede.
        Only one thread performs the API call; others wait for the result.

        Returns the new snapshot on success, None on failure.
        Persists the result to binance_balance_snapshots.
        """
        with _cache_lock:
            # Double-check inside lock: another thread may have refreshed already
            global _cached_snapshot, _last_refresh_at
            if _last_refresh_at is not None:
                ttl = timedelta(seconds=self._settings.binance_balance_cache_ttl_seconds)
                if (now - _last_refresh_at) <= ttl and _cached_snapshot is not None:
                    return _cached_snapshot  # Already fresh from concurrent refresh

            # Perform the API call while holding the lock (stampede protection)
            wallet_type = self._settings.binance_balance_wallet_type
            currency = self._settings.binance_balance_currency

            try:
                response = self._client.get_balance(
                    wallet_type=wallet_type,
                    currency=currency,
                )
                snapshot = BinanceSnapshot(
                    balance_usdt=response.balance_usdt,
                    wallet_type=response.wallet_type,
                    currency=response.currency,
                    verified_at=now,
                    is_trusted=True,
                    is_fresh=True,
                    error_code=None,
                    error_message=None,
                )
                _cached_snapshot = snapshot
                _last_refresh_at = now

                self._persist_snapshot(
                    snapshot=snapshot,
                    balance_usdt=response.balance_usdt,
                    wallet_type=wallet_type,
                    currency=currency,
                    verified_at=now,
                )
                logger.info(
                    "binance_balance_refresh_ok wallet=%s currency=%s",
                    wallet_type,
                    currency,
                )
                return snapshot

            except BinancePayError as exc:
                error_code = exc.error_code or "BINANCE_ERROR"
                safe_msg = exc.safe_message

                logger.warning(
                    "binance_balance_refresh_failed code=%s msg=%s",
                    error_code,
                    safe_msg,
                )
                # Update refresh timestamp even on failure (prevents tight retry loops)
                _last_refresh_at = now

                self._persist_snapshot(
                    snapshot=None,
                    balance_usdt=None,
                    wallet_type=wallet_type,
                    currency=currency,
                    verified_at=None,
                    error_code=error_code[:50],
                    error_message=safe_msg[:500],
                )
                return None

    def _persist_snapshot(
        self,
        *,
        snapshot: BinanceSnapshot | None,
        balance_usdt: Decimal | None,
        wallet_type: str,
        currency: str,
        verified_at: datetime | None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Persist the balance call result to binance_balance_snapshots.

        This is an audit record. The in-memory cache remains the
        authoritative freshness source.

        SECURITY: Never persists API key, secret, or signatures.
        """
        try:
            row = BinanceBalanceSnapshot(
                wallet_type=wallet_type,
                currency=currency,
                balance_usdt=balance_usdt,
                verified_at=verified_at,
                is_trusted=snapshot is not None and snapshot.is_trusted,
                error_code=error_code,
                error_message=error_message,
            )
            self._db.add(row)
            self._db.flush()
        except Exception as persist_exc:
            # Persistence failure must not block the balance read result
            logger.warning("binance_snapshot_persist_failed: %s", type(persist_exc).__name__)

    @staticmethod
    def _build_failure_snapshot(
        *,
        error_code: str,
        error_message: str,
        now: datetime,
    ) -> BinanceSnapshot:
        """Build a fail-closed snapshot for error cases."""
        return BinanceSnapshot(
            balance_usdt=None,
            wallet_type="UNKNOWN",
            currency="USDT",
            verified_at=None,
            is_trusted=False,
            is_fresh=False,
            error_code=error_code,
            error_message=error_message,
        )


# ---------------------------------------------------------------------------
# Financial capacity result dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FinancialCapacityResult:
    """Result of a JIT financial capacity calculation.

    Attributes:
        available_usdt:           Net available USDT after reservations and reserve.
        balance_usdt:             Raw verified Binance balance (None if untrusted).
        active_reservations_usdt: Total USDT held by active reservations.
        safety_reserve_usdt:      Configured safety reserve.
        capacity:                 Number of units purchasable at supplier cost.
        is_trusted:               True if balance source was verified and fresh.
        reason:                   Human-readable diagnostics (not customer-facing).
    """

    available_usdt: Decimal
    balance_usdt: Decimal | None
    active_reservations_usdt: Decimal
    safety_reserve_usdt: Decimal
    capacity: int
    is_trusted: bool
    reason: str
