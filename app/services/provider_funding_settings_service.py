"""app/services/provider_funding_settings_service.py

Admin-controlled global provider funding configuration.

Follows the established PricingSettingsService pattern:
  - ProviderFundingSettings table stores a single row (id=1 — singleton).
  - When the row exists, the funding engine reads from here.
  - When no row exists, defaults to PROVIDER_WALLET (safe, no behavior change).
  - Every write records an AuditLog entry for traceability.

Invariants:
  - Changing the funding_mode ONLY affects future orders.
    Existing orders retain their captured funding_mode — immutable after creation.
  - BINANCE_JIT can only be set if:
      (a) The caller acknowledges the mode requires Phase 6 payout services.
      (b) This service validates the mode string but does NOT validate Binance
          credentials or binance_uid readiness — that is the caller's responsibility.
  - This service NEVER reads, logs, or returns Binance credentials.
  - Safety reserve must be >= 0.  No upper bound is enforced here; callers
    should display a warning for unreasonably large values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AuditLog, ProviderFundingSettings
from ..state_machine import FundingMode, BINANCE_JIT_SUPPORTED_SLUGS


# ---------------------------------------------------------------------------
# Validation limits
# ---------------------------------------------------------------------------

_SAFETY_RESERVE_MIN = Decimal("0")
_SAFETY_RESERVE_MAX = Decimal("100000")  # sanity ceiling; no real business limit


# ---------------------------------------------------------------------------
# Effective settings dataclass (returned to callers)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveProviderFundingSettings:
    """Resolved provider funding configuration.

    Attributes:
        funding_mode:                Active FundingMode string.
        binance_safety_reserve_usdt: Minimum USDT safety buffer.
        source:                      'database' | 'env_defaults'
    """

    funding_mode: str
    binance_safety_reserve_usdt: Decimal
    source: str


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ProviderFundingSettingsService:
    """Read and update the ProviderFundingSettings singleton.

    Usage:
        svc = ProviderFundingSettingsService(db)
        effective = svc.get_effective(settings)
        svc.update(funding_mode="BINANCE_JIT", updated_by="admin@example.com", ...)
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def get_singleton(self) -> ProviderFundingSettings | None:
        """Return the raw DB singleton row, or None if not yet seeded."""
        return self._db.scalar(
            select(ProviderFundingSettings).where(
                ProviderFundingSettings.id == ProviderFundingSettings.SINGLETON_ID
            )
        )

    def get_effective(self, settings: Settings) -> EffectiveProviderFundingSettings:
        """Return the effective funding settings (DB first, env fallback).

        If no DB row exists, falls back to:
          - funding_mode:                PROVIDER_WALLET
          - binance_safety_reserve_usdt: settings.binance_safety_reserve_usdt
        """
        row = self.get_singleton()
        if row is not None:
            return EffectiveProviderFundingSettings(
                funding_mode=row.funding_mode,
                binance_safety_reserve_usdt=row.binance_safety_reserve_usdt,
                source="database",
            )

        # No DB row — use env defaults.
        return EffectiveProviderFundingSettings(
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            binance_safety_reserve_usdt=Decimal(
                str(settings.binance_safety_reserve_usdt)
            ),
            source="env_defaults",
        )

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def update(
        self,
        *,
        funding_mode: str,
        binance_safety_reserve_usdt: Decimal | None = None,
        updated_by: str,
    ) -> ProviderFundingSettings:
        """Create or update the funding settings singleton.

        Args:
            funding_mode:                Must be a valid FundingMode value.
            binance_safety_reserve_usdt: Optional new safety reserve.
                                         If None, keeps the current value (or
                                         default 10 USDT for a new row).
            updated_by:                  Admin identifier for audit trail.

        Returns:
            The updated ProviderFundingSettings row.

        Raises:
            ValueError: If funding_mode is not a recognized FundingMode value,
                        or if binance_safety_reserve_usdt is out of bounds.
        """
        # Validate mode
        try:
            validated_mode = FundingMode(funding_mode)
        except ValueError:
            valid_modes = [m.value for m in FundingMode]
            raise ValueError(
                f"Invalid funding_mode '{funding_mode}'. "
                f"Must be one of: {valid_modes}."
            )

        # Validate safety reserve
        if binance_safety_reserve_usdt is not None:
            reserve = Decimal(str(binance_safety_reserve_usdt))
            if reserve < _SAFETY_RESERVE_MIN:
                raise ValueError(
                    f"binance_safety_reserve_usdt must be >= {_SAFETY_RESERVE_MIN}."
                )
            if reserve > _SAFETY_RESERVE_MAX:
                raise ValueError(
                    f"binance_safety_reserve_usdt must be <= {_SAFETY_RESERVE_MAX}."
                )

        now = datetime.now(UTC)
        row = self.get_singleton()

        if row is None:
            # Create the singleton row
            row = ProviderFundingSettings(
                id=ProviderFundingSettings.SINGLETON_ID,
                funding_mode=validated_mode.value,
                binance_safety_reserve_usdt=(
                    Decimal(str(binance_safety_reserve_usdt))
                    if binance_safety_reserve_usdt is not None
                    else Decimal("10.00000000")
                ),
                updated_at=now,
                updated_by=updated_by,
            )
            self._db.add(row)
        else:
            old_mode = row.funding_mode
            old_reserve = row.binance_safety_reserve_usdt

            row.funding_mode = validated_mode.value
            if binance_safety_reserve_usdt is not None:
                row.binance_safety_reserve_usdt = Decimal(str(binance_safety_reserve_usdt))
            row.updated_at = now
            row.updated_by = updated_by

            # Record audit log for the change
            self._db.add(
                AuditLog(
                    order_id=None,
                    actor_type="admin",
                    actor_id=updated_by,
                    event_type="PROVIDER_FUNDING_SETTINGS_CHANGED",
                    from_state=old_mode,
                    to_state=validated_mode.value,
                    details={
                        "old_funding_mode": old_mode,
                        "new_funding_mode": validated_mode.value,
                        "old_binance_safety_reserve_usdt": str(old_reserve),
                        "new_binance_safety_reserve_usdt": str(row.binance_safety_reserve_usdt),
                        "updated_by": updated_by,
                    },
                )
            )

        self._db.commit()
        return row
