"""app/services/pricing_settings_service.py

Admin-controlled global pricing configuration.

The pricing engine reads from this service instead of .env constants so that
operators can adjust markup, minimum profit, gateway fee estimate, and risk reserve
without source-code changes or redeployment.

Architecture:
  - PricingSettings table stores a single row (id=1 — singleton pattern).
  - When the row exists, it overrides .env-based pricing defaults.
  - When no row exists (fresh install or reset), the service returns an
    EffectivePricing object derived from the current Settings/.env values.
  - Every write records an AuditLog entry so changes are traceable.

Invariants:
  - Changes never touch existing Order financial snapshots.
  - estimated_gateway_fee_percent is clearly labelled as ESTIMATED; the Sha7nawy
    payment API does not expose the actual fee.
  - The service does NOT store or log credentials.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AuditLog, PricingSettings
from ..pricing import money


# ---------------------------------------------------------------------------
# Validation limits
# ---------------------------------------------------------------------------

_MARKUP_MIN = Decimal("0")
_MARKUP_MAX = Decimal("999")        # sanity upper bound

_MIN_PROFIT_MIN = Decimal("0")

# Sha7nawy does not publish an official fee table.
# We cap at 99 to prevent the engine from producing negative customer prices.
_FEE_MIN = Decimal("0")
_FEE_MAX = Decimal("99.99")

_RESERVE_MIN = Decimal("0")
_RESERVE_MAX = Decimal("99999")     # no hard business ceiling


# ---------------------------------------------------------------------------
# Effective pricing dataclass (resolved from DB or .env)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EffectivePricing:
    """Resolved pricing parameters used by the pricing engine.

    Attributes:
        markup_type:    Always "percentage" when sourced from DB settings.
                        May be "fixed" when falling back to .env defaults.
        markup_value:   Numeric value for the markup (percent or EGP fixed).
        min_profit:     Minimum profit per unit in EGP.
        gateway_fee_percent: ESTIMATED gateway fee (not official Sha7nawy rate).
        risk_reserve:   Risk reserve per unit in EGP.
        source:         "database" | "env_defaults" — for diagnostics only.
    """
    markup_type: str
    markup_value: Decimal
    min_profit: Decimal
    gateway_fee_percent: Decimal
    risk_reserve: Decimal
    source: str


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PricingSettingsService:
    """Read/write global admin pricing settings."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def get_current(self) -> PricingSettings | None:
        """Return the active PricingSettings row, or None if not yet configured."""
        return self.db.get(PricingSettings, PricingSettings.SINGLETON_ID)

    def get_effective(self, settings: Settings) -> EffectivePricing:
        """Return the effective pricing parameters.

        Priority:
          1. DB PricingSettings row (admin-configured via Telegram commands)
          2. .env / Settings defaults (initial values before any admin change)

        Args:
            settings: Application Settings object (read-only reference for defaults).

        Returns:
            EffectivePricing — immutable, safe to pass across service boundaries.
        """
        db_row = self.get_current()
        if db_row is not None:
            return EffectivePricing(
                markup_type="percentage",
                markup_value=money(db_row.default_markup_percent),
                min_profit=money(db_row.min_profit_egp),
                gateway_fee_percent=money(db_row.estimated_gateway_fee_percent),
                risk_reserve=money(db_row.risk_reserve_egp),
                source="database",
            )
        # Fall back to .env defaults
        fee = Decimal(str(
            settings.payment_gateway_fee_percent or settings.default_payment_fee_percent
        ))
        return EffectivePricing(
            markup_type=settings.default_markup_type,
            markup_value=Decimal(str(settings.default_markup_value)),
            min_profit=Decimal(str(settings.min_profit)),
            gateway_fee_percent=fee,
            risk_reserve=Decimal(str(settings.default_risk_reserve)),
            source="env_defaults",
        )

    def describe(self, settings: Settings) -> dict[str, Any]:
        """Return a human-readable dict of effective pricing for admin display."""
        ep = self.get_effective(settings)
        db_row = self.get_current()
        effective_fx = self.get_effective_fx_rate(settings)
        return {
            "source": ep.source,
            "markup_type": ep.markup_type,
            "markup_value": ep.markup_value,
            "min_profit_egp": ep.min_profit,
            "estimated_gateway_fee_percent": ep.gateway_fee_percent,
            "risk_reserve_egp": ep.risk_reserve,
            "manual_usd_to_egp_rate": db_row.manual_usd_to_egp_rate if db_row else None,
            "live_usd_to_egp_rate": db_row.live_usd_to_egp_rate if db_row else None,
            "rate_mode": db_row.rate_mode if db_row else "MANUAL",
            "admin_spread_egp": db_row.admin_spread_egp if db_row else Decimal("0.00"),
            "effective_fx_rate": effective_fx,
            "fx_available": effective_fx is not None,
            "live_rate_updated_at": db_row.live_rate_updated_at if db_row else None,
            "live_rate_source": db_row.live_rate_source if db_row else None,
            "last_updated_at": db_row.updated_at if db_row else None,
            "last_updated_by": db_row.updated_by if db_row else "system (env defaults)",
        }

    # ------------------------------------------------------------------
    # Exchange rate engine
    # ------------------------------------------------------------------

    def get_effective_fx_rate(self, settings: Settings | None = None) -> Decimal | None:
        """Return the effective USD/EGP exchange rate for pricing and conversions.

        Rules:
          - If row is absent: return None (fail closed).
          - If rate_mode == 'MANUAL':
              Return manual_usd_to_egp_rate if positive, finite Decimal.
              Return None if missing, zero, negative, malformed, or non-finite.
          - If rate_mode == 'AUTO_LIVE':
              Check live_usd_to_egp_rate and live_rate_updated_at.
              If either is missing, return None (fail closed).
              If rate is not positive or not finite, return None.
              Check staleness: if older than fx_stale_threshold_hours (default 4h),
              return None (stale feed - fail closed).
              Check bounds: if settings provided and rate outside [fx_rate_min_egp, fx_rate_max_egp],
              return None (sanity check - fail closed).
              Compute effective = live_rate + admin_spread_egp.
              Return money(effective) if > 0 and finite, else None.
          - Any other mode: return None.
        """
        row = self.get_current()
        if row is None:
            return None

        mode = (row.rate_mode or "MANUAL").upper()
        if mode == "MANUAL":
            rate = row.manual_usd_to_egp_rate
            if rate is None:
                return None
            try:
                dec = Decimal(str(rate))
                if dec <= Decimal("0") or not dec.is_finite():
                    return None
                return money(dec)
            except Exception:
                return None

        elif mode == "AUTO_LIVE":
            live_rate = row.live_usd_to_egp_rate
            updated_at = row.live_rate_updated_at
            if live_rate is None or updated_at is None:
                return None

            try:
                live_dec = Decimal(str(live_rate))
                if live_dec <= Decimal("0") or not live_dec.is_finite():
                    return None
            except Exception:
                return None

            # Staleness check
            now = datetime.now(UTC)
            updated_utc = updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=UTC)
            stale_threshold_hours = settings.fx_stale_threshold_hours if settings else 4
            age_seconds = (now - updated_utc).total_seconds()
            if age_seconds < 0 or age_seconds > (stale_threshold_hours * 3600):
                return None

            # Sanity bounds check
            if settings is not None:
                if live_dec < settings.fx_rate_min_egp or live_dec > settings.fx_rate_max_egp:
                    return None

            spread = Decimal(str(row.admin_spread_egp or "0.00"))
            effective = live_dec + spread
            if effective <= Decimal("0") or not effective.is_finite():
                return None
            return money(effective)

        return None

    def is_cryptobot_pricing_available(self, settings: Settings | None = None) -> bool:
        """Return True if an effective exchange rate is currently configured and valid."""
        return self.get_effective_fx_rate(settings=settings) is not None


    # ------------------------------------------------------------------
    # Write (admin only — caller must verify admin identity before calling)
    # ------------------------------------------------------------------

    def update(
        self,
        admin_telegram_id: int,
        *,
        markup_percent: Decimal | None = None,
        min_profit_egp: Decimal | None = None,
        gateway_fee_percent: Decimal | None = None,
        risk_reserve_egp: Decimal | None = None,
        manual_usd_to_egp_rate: Decimal | None = None,
        live_usd_to_egp_rate: Decimal | None = None,
        rate_mode: str | None = None,
        admin_spread_egp: Decimal | None = None,
        live_rate_source: str | None = None,
        settings: Settings | None = None,
    ) -> PricingSettings:
        """Update one or more global pricing settings.

        Validates all provided values before writing. Creates or updates the
        singleton row and emits an AuditLog entry per changed field.

        Args:
            admin_telegram_id: Telegram user ID of the requesting admin.
                               Used for audit trail only, not for authorization.
                               Authorization must be done by the caller.
            markup_percent:    New default markup % (0–999).
            min_profit_egp:    New minimum profit in EGP (≥ 0).
            gateway_fee_percent: New ESTIMATED gateway fee % (0–99.99).
            risk_reserve_egp:  New risk reserve in EGP (≥ 0).
            settings:          Current Settings object (used to populate a new row
                               with full defaults if creating for the first time).

        Returns:
            Updated PricingSettings row.

        Raises:
            ValueError: If any provided value fails validation.
        """
        # Validate all supplied values before touching the DB
        if markup_percent is not None:
            _validate_range(markup_percent, _MARKUP_MIN, _MARKUP_MAX, "markup_percent")
        if min_profit_egp is not None:
            _validate_range(min_profit_egp, _MIN_PROFIT_MIN, None, "min_profit_egp")
        if gateway_fee_percent is not None:
            _validate_range(gateway_fee_percent, _FEE_MIN, _FEE_MAX, "gateway_fee_percent")
        if risk_reserve_egp is not None:
            _validate_range(risk_reserve_egp, _RESERVE_MIN, _RESERVE_MAX, "risk_reserve_egp")
        if manual_usd_to_egp_rate is not None:
            if manual_usd_to_egp_rate <= Decimal("0") or not manual_usd_to_egp_rate.is_finite():
                raise ValueError(f"manual_usd_to_egp_rate must be positive and finite (got {manual_usd_to_egp_rate})")
        if rate_mode is not None:
            clean_mode = rate_mode.strip().upper()
            if clean_mode not in {"MANUAL", "AUTO_LIVE"}:
                raise ValueError(f"rate_mode must be 'MANUAL' or 'AUTO_LIVE' (got {rate_mode})")
        if admin_spread_egp is not None:
            if not admin_spread_egp.is_finite():
                raise ValueError("admin_spread_egp must be finite")

        now = datetime.now(UTC)
        admin_str = str(admin_telegram_id)

        row = self.db.get(PricingSettings, PricingSettings.SINGLETON_ID)
        changes: list[dict[str, Any]] = []

        if row is None:
            # First time — bootstrap from env or supplied values
            eff = self.get_effective(settings) if settings else None
            row = PricingSettings(
                id=PricingSettings.SINGLETON_ID,
                default_markup_percent=money(markup_percent if markup_percent is not None else (eff.markup_value if eff else Decimal("20"))),
                min_profit_egp=money(min_profit_egp if min_profit_egp is not None else (eff.min_profit if eff else Decimal("0"))),
                estimated_gateway_fee_percent=money(gateway_fee_percent if gateway_fee_percent is not None else (eff.gateway_fee_percent if eff else Decimal("0"))),
                risk_reserve_egp=money(risk_reserve_egp if risk_reserve_egp is not None else (eff.risk_reserve if eff else Decimal("0"))),
                updated_at=now,
                updated_by=admin_str,
            )
            self.db.add(row)
            self.db.flush()
            changes.append({"field": "ALL", "old": None, "new": "initial_configuration"})
        else:
            # Update only the supplied fields
            if markup_percent is not None:
                old = row.default_markup_percent
                row.default_markup_percent = money(markup_percent)
                changes.append({"field": "default_markup_percent", "old": str(old), "new": str(money(markup_percent))})
            if min_profit_egp is not None:
                old = row.min_profit_egp
                row.min_profit_egp = money(min_profit_egp)
                changes.append({"field": "min_profit_egp", "old": str(old), "new": str(money(min_profit_egp))})
            if gateway_fee_percent is not None:
                old = row.estimated_gateway_fee_percent
                row.estimated_gateway_fee_percent = money(gateway_fee_percent)
                changes.append({"field": "estimated_gateway_fee_percent", "old": str(old), "new": str(money(gateway_fee_percent))})
            if risk_reserve_egp is not None:
                old = row.risk_reserve_egp
                row.risk_reserve_egp = money(risk_reserve_egp)
                changes.append({"field": "risk_reserve_egp", "old": str(old), "new": str(money(risk_reserve_egp))})
            if manual_usd_to_egp_rate is not None:
                old = row.manual_usd_to_egp_rate
                row.manual_usd_to_egp_rate = money(manual_usd_to_egp_rate)
                changes.append({"field": "manual_usd_to_egp_rate", "old": str(old) if old else None, "new": str(money(manual_usd_to_egp_rate))})
            if live_usd_to_egp_rate is not None:
                old = row.live_usd_to_egp_rate
                row.live_usd_to_egp_rate = money(live_usd_to_egp_rate)
                row.live_rate_updated_at = now
                changes.append({"field": "live_usd_to_egp_rate", "old": str(old) if old else None, "new": str(money(live_usd_to_egp_rate))})
            if rate_mode is not None:
                clean_mode = rate_mode.strip().upper()
                old = row.rate_mode
                row.rate_mode = clean_mode
                changes.append({"field": "rate_mode", "old": old, "new": clean_mode})
            if admin_spread_egp is not None:
                old = row.admin_spread_egp
                row.admin_spread_egp = money(admin_spread_egp)
                changes.append({"field": "admin_spread_egp", "old": str(old) if old else None, "new": str(money(admin_spread_egp))})
            if live_rate_source is not None:
                row.live_rate_source = live_rate_source
            row.updated_at = now
            row.updated_by = admin_str

        # Emit AuditLog entries — one per changed field (or one for initial creation)
        for change in changes:
            self.db.add(AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=admin_str,
                event_type="PRICING_SETTINGS_CHANGED",
                from_state=change.get("old"),
                to_state=change.get("new"),
                details={"field": change["field"]},
            ))
        self.db.commit()
        return row

    def reset_to_env_defaults(self, admin_telegram_id: int) -> None:
        """Delete the DB settings row, reverting the engine to .env defaults.

        Records an audit log entry for traceability.
        """
        row = self.db.get(PricingSettings, PricingSettings.SINGLETON_ID)
        if row:
            self.db.add(AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_telegram_id),
                event_type="PRICING_SETTINGS_RESET",
                from_state="database",
                to_state="env_defaults",
                details={"action": "reset_to_env_defaults"},
            ))
            self.db.delete(row)
            self.db.commit()


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _validate_range(value: Decimal, minimum: Decimal | None, maximum: Decimal | None, field: str) -> None:
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be >= {minimum} (got {value})")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} must be <= {maximum} (got {value})")
