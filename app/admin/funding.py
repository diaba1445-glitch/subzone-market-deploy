"""app/admin/funding.py — Admin API for Provider Funding Architecture (Phase 1).

Endpoints:
    GET  /api/v1/admin/funding/settings
        Return the current effective global funding configuration.
    PUT  /api/v1/admin/funding/settings
        Update the global funding mode and optional safety reserve.
    GET  /api/v1/admin/funding/providers
        Return JIT readiness status for all providers.
    PUT  /api/v1/admin/funding/providers/{provider_id}/binance-uid
        Set or clear the Binance UID for a provider.

Design invariants:
  - Binance credentials are NEVER returned in any response.
  - binance_uid_hint masks all but first 4 + last 4 characters.
  - Only providers in BINANCE_JIT_SUPPORTED_SLUGS show a UID input;
    other providers show a clear 'Binance JIT unavailable' label.
  - All writes are recorded in AuditLog via ProviderFundingSettingsService.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin, require_superadmin
from ..config import Settings, get_settings
from ..db import get_db
from ..integrations.binance.exceptions import BinancePayoutNotConfiguredError
from ..integrations.prodseller_telegram import mask_uid
from ..integrations.prodseller_telegram.exceptions import (
    ProdSellerConcurrencyError,
    ProdSellerConfigError,
)
from ..models import AdminUser, Provider
from ..schemas import (
    ProdSellerLiveFundingTestRequest,
    ProdSellerLiveFundingTestResponse,
    ProviderBinanceUidUpdate,
    ProviderFundingModeUpdate,
    ProviderFundingSettingsResponse,
    ProviderFundingStatusItem,
    ProviderFundingStatusResponse,
)
from ..services.admin_audit import log_admin_audit
from ..services.funding.prodseller_funding import (
    ProdSellerFundingOutcome,
    execute_controlled_live_test,
)
from ..services.provider_funding_settings_service import ProviderFundingSettingsService
from ..state_machine import BINANCE_JIT_SUPPORTED_SLUGS, FundingMode


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/funding", tags=["Admin Funding"])


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _uid_hint(uid: str | None) -> str | None:
    """Mask a Binance UID to show only first 4 and last 4 characters.

    Example: '123456789012' → '1234...9012'
    Returns None if uid is empty or None.
    """
    if not uid or not uid.strip():
        return None
    uid = uid.strip()
    if len(uid) <= 8:
        return "*" * len(uid)  # too short to show any real characters
    return f"{uid[:4]}...{uid[-4:]}"


def _build_status_item(
    provider: Provider,
    global_mode: str,
) -> ProviderFundingStatusItem:
    """Build the funding readiness summary for a single provider."""
    slug = (provider.slug or "").strip().lower()
    supports_jit = slug in BINANCE_JIT_SUPPORTED_SLUGS
    uid = (provider.binance_uid or "").strip()
    uid_configured = bool(uid)
    is_binance_jit_global = global_mode == FundingMode.BINANCE_JIT.value

    reasons: list[str] = []
    if not supports_jit:
        reasons.append(
            f"Provider '{slug}' does not support BINANCE_JIT (USD-denominated or not in supported list)."
        )
    if supports_jit and not uid_configured:
        reasons.append("Binance UID not configured for this provider.")
    if supports_jit and not is_binance_jit_global:
        reasons.append("Global funding mode is not BINANCE_JIT.")

    jit_ready = supports_jit and uid_configured and is_binance_jit_global

    return ProviderFundingStatusItem(
        provider_id=provider.id,
        slug=provider.slug,
        name=provider.name,
        is_active=provider.is_active,
        supports_binance_jit=supports_jit,
        binance_uid_configured=uid_configured,
        binance_uid_hint=_uid_hint(uid) if uid_configured else None,
        jit_ready=jit_ready,
        unavailable_reason="; ".join(reasons) if reasons else None,
    )


# ---------------------------------------------------------------------------
# GET /settings — read current effective global funding configuration
# ---------------------------------------------------------------------------


@router.get(
    "/settings",
    response_model=ProviderFundingSettingsResponse,
    summary="Get global provider funding configuration",
)
def get_funding_settings(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> ProviderFundingSettingsResponse:
    """Return the current global provider funding settings.

    Binance credentials are NEVER included in the response.
    Only a boolean flag (binance_is_configured) is returned.
    """
    svc = ProviderFundingSettingsService(db)
    effective = svc.get_effective(settings)
    row = svc.get_singleton()

    return ProviderFundingSettingsResponse(
        funding_mode=effective.funding_mode,
        binance_safety_reserve_usdt=effective.binance_safety_reserve_usdt,
        source=effective.source,
        binance_is_configured=settings.binance_is_configured(),
        binance_jit_supported_slugs=sorted(BINANCE_JIT_SUPPORTED_SLUGS),
        updated_at=row.updated_at if row else None,
        updated_by=row.updated_by if row else None,
    )


# ---------------------------------------------------------------------------
# PUT /settings — update global funding mode
# ---------------------------------------------------------------------------


@router.put(
    "/settings",
    response_model=ProviderFundingSettingsResponse,
    summary="Update global provider funding mode",
)
def update_funding_settings(
    body: ProviderFundingModeUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> ProviderFundingSettingsResponse:
    """Update the global provider funding mode.

    When switching to BINANCE_JIT:
      - Binance Pay API credentials must be configured in the environment.
      - Each provider that will be funded via JIT must have a binance_uid set.
      - All BINANCE_JIT capacity checks fail-closed in Phase 1 (no real
        Binance balance service yet).  Orders will be blocked until Phase 4+.

    When switching back to PROVIDER_WALLET:
      - Existing PROVIDER_WALLET behavior is restored immediately.
      - No existing orders are affected.

    Risk classification: HIGH — affects all future order creation.
    """
    # Guard: prevent switching to BINANCE_JIT if credentials are absent.
    if body.funding_mode == FundingMode.BINANCE_JIT.value:
        if not settings.binance_is_configured():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Cannot switch to BINANCE_JIT: Binance Pay API credentials "
                    "(BINANCE_PAY_API_KEY and BINANCE_PAY_API_SECRET) are not configured. "
                    "Set these environment variables and redeploy before activating BINANCE_JIT mode."
                ),
            )

    actor_id = str(getattr(admin, "username", None) or getattr(admin, "id", "unknown"))

    try:
        svc = ProviderFundingSettingsService(db)
        row = svc.update(
            funding_mode=body.funding_mode,
            binance_safety_reserve_usdt=body.binance_safety_reserve_usdt,
            updated_by=actor_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    logger.info(
        "provider_funding_mode_changed",
        extra={
            "fields": {
                "new_mode": row.funding_mode,
                "updated_by": actor_id,
            }
        },
    )

    effective = ProviderFundingSettingsService(db).get_effective(settings)
    return ProviderFundingSettingsResponse(
        funding_mode=effective.funding_mode,
        binance_safety_reserve_usdt=effective.binance_safety_reserve_usdt,
        source=effective.source,
        binance_is_configured=settings.binance_is_configured(),
        binance_jit_supported_slugs=sorted(BINANCE_JIT_SUPPORTED_SLUGS),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


# ---------------------------------------------------------------------------
# GET /providers — JIT readiness status for all providers
# ---------------------------------------------------------------------------


@router.get(
    "/providers",
    response_model=ProviderFundingStatusResponse,
    summary="Get JIT funding readiness status for all providers",
)
def get_provider_funding_status(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> ProviderFundingStatusResponse:
    """Return the BINANCE_JIT readiness status for all registered providers.

    Providers that do not support BINANCE_JIT (e.g. Reseller, whose cost
    currency is USD) are clearly labeled as unavailable for JIT configuration.

    Binance UIDs are masked (first 4 + last 4 chars shown only).
    """
    svc = ProviderFundingSettingsService(db)
    effective = svc.get_effective(settings)

    providers = list(db.scalars(select(Provider).order_by(Provider.id.asc())))
    items = [_build_status_item(p, effective.funding_mode) for p in providers]

    return ProviderFundingStatusResponse(
        global_funding_mode=effective.funding_mode,
        binance_is_configured=settings.binance_is_configured(),
        providers=items,
        updated_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# PUT /providers/{provider_id}/binance-uid — set or clear a provider's UID
# ---------------------------------------------------------------------------


@router.put(
    "/providers/{provider_id}/binance-uid",
    response_model=ProviderFundingStatusItem,
    summary="Set or clear a provider's Binance UID for JIT funding",
)
def update_provider_binance_uid(
    provider_id: int,
    body: ProviderBinanceUidUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> ProviderFundingStatusItem:
    """Set or clear the Binance UID for a specific provider.

    Only providers whose slug is in BINANCE_JIT_SUPPORTED_SLUGS may have a
    Binance UID configured.  Attempting to set a UID on an unsupported provider
    (e.g. Reseller) returns HTTP 422 with a clear explanation.

    Clearing the UID (null or empty string) disables BINANCE_JIT funding
    for that provider without affecting global mode.

    Binance UIDs are not credentials — they identify a payout destination.
    They are safe to persist in the database, but must not be confused with
    API keys or secrets.
    """
    provider = db.scalar(select(Provider).where(Provider.id == provider_id))
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Provider with id={provider_id} not found.",
        )

    slug = (provider.slug or "").strip().lower()
    new_uid = (body.binance_uid or "").strip() or None  # normalize empty string → None

    # Guard: unsupported providers must not be configured for JIT.
    if new_uid is not None and slug not in BINANCE_JIT_SUPPORTED_SLUGS:
        supported_display = sorted(BINANCE_JIT_SUPPORTED_SLUGS)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Provider '{slug}' (id={provider_id}) does not support BINANCE_JIT funding. "
                f"Only the following providers can have a Binance UID configured: {supported_display}. "
                "Reseller is excluded because its cost currency is USD (not USDT)."
            ),
        )

    actor_id = str(getattr(admin, "username", None) or getattr(admin, "id", "unknown"))
    old_uid = provider.binance_uid

    provider.binance_uid = new_uid
    db.commit()

    logger.info(
        "provider_binance_uid_updated",
        extra={
            "fields": {
                "provider_id": provider_id,
                "provider_slug": slug,
                "uid_was_set": old_uid is not None,
                "uid_is_now_set": new_uid is not None,
                "updated_by": actor_id,
            }
        },
    )

    # Read current effective mode for status computation
    svc = ProviderFundingSettingsService(db)
    effective = svc.get_effective(settings)

    return _build_status_item(provider, effective.funding_mode)


# ---------------------------------------------------------------------------
# Phase 4 — Binance Balance Diagnostics
# ---------------------------------------------------------------------------


@router.get("/balance-diagnostics")
def get_balance_diagnostics(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> dict:
    """Return sanitized Binance balance diagnostics for admin inspection.

    Phase 4 — read-only. No balance refresh is forced by this endpoint.
    Returns the current cached snapshot state.

    SECURITY:
      - API key and secret are NEVER included in this response.
      - Only sanitized error codes and messages are returned.
      - Customer APIs must NOT expose this endpoint.

    Response fields:
      funding_mode:              Current effective funding mode.
      binance_configured:        Whether API credentials are set.
      wallet_type:               Configured wallet type (e.g. FUNDING_WALLET).
      currency:                  Configured currency (e.g. USDT).
      verified_balance_usdt:     Last verified balance, or null if unavailable.
      active_reservations_usdt:  USDT held by active PENDING/CONFIRMED reservations.
      safety_reserve_usdt:       Configured safety reserve.
      available_capital_usdt:    Net available = balance - reservations - reserve.
      last_verified_at:          ISO timestamp of last successful Binance API call.
      is_fresh:                  True if snapshot is within cache TTL.
      is_trusted:                True if snapshot is verified and within stale window.
      error_code:                Sanitized error code on failure, else null.
      error_message:             Sanitized error description on failure, else null.
    """
    from ..services.binance_balance import BinanceBalanceService
    from ..services.reservation_service import ReservationService
    from ..services.provider_funding_settings_service import ProviderFundingSettingsService

    funding_svc = ProviderFundingSettingsService(db)
    effective_funding = funding_svc.get_effective(settings)

    # Get current cached balance (no forced refresh — diagnostics only)
    balance_svc = BinanceBalanceService(db, settings)
    snapshot = balance_svc.get_balance(live=False)

    # Active reservations
    reservation_svc = ReservationService(db)
    active_reserved = reservation_svc.get_active_reserved_usdt()

    # Safety reserve
    safety_reserve = effective_funding.binance_safety_reserve_usdt

    # Available capital (only meaningful when trusted)
    if snapshot.is_trusted and snapshot.balance_usdt is not None:
        available = max(
            Decimal("0"),
            snapshot.balance_usdt - active_reserved - safety_reserve,
        )
        available_str = str(available)
        balance_str = str(snapshot.balance_usdt)
    else:
        available_str = None
        balance_str = None

    return {
        "funding_mode": effective_funding.funding_mode,
        "binance_configured": settings.binance_is_configured(),
        "wallet_type": settings.binance_balance_wallet_type,
        "currency": settings.binance_balance_currency,
        "verified_balance_usdt": balance_str,
        "active_reservations_usdt": str(active_reserved),
        "safety_reserve_usdt": str(safety_reserve),
        "available_capital_usdt": available_str,
        "last_verified_at": (
            snapshot.verified_at.isoformat() if snapshot.verified_at else None
        ),
        "is_fresh": snapshot.is_fresh,
        "is_trusted": snapshot.is_trusted,
        "error_code": snapshot.error_code,
        "error_message": snapshot.error_message,
    }


# ---------------------------------------------------------------------------
# Phase 5 — Payout Diagnostics and Admin Resolution
# ---------------------------------------------------------------------------


@router.get("/payout-diagnostics")
def get_payout_diagnostics(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> dict:
    """Return Phase 5 payout configuration status and non-terminal attempt summary.

    Returns:
        payout_configured:   True if all payout gates pass.
        payout_enabled:      True if BINANCE_PAYOUT_ENABLED=True.
        fee_policy_verified: True if BINANCE_PAYOUT_FEE_POLICY_VERIFIED=True.
        fee_buffer_pct:      Configured BINANCE_PAYOUT_FEE_BUFFER_PCT.
        fee_buffer_usdt:     Configured BINANCE_PAYOUT_FEE_BUFFER_USDT.
        pending_attempts:    Count of PENDING attempts.
        unknown_attempts:    Count of UNKNOWN attempts.
        mrr_attempts:        Count of MANUAL_REVIEW_REQUIRED attempts.
        recent_attempts:     Last 10 non-terminal attempt summaries.

    Security: credentials are NEVER returned.
    """
    from sqlalchemy import func
    from ..models import BinancePayoutAttempt
    from ..services.binance_payout import _NON_TERMINAL_STATUSES

    # Count by status
    status_counts: dict[str, int] = {}
    rows = db.execute(
        select(
            BinancePayoutAttempt.system_status,
            func.count(BinancePayoutAttempt.id),
        )
        .where(BinancePayoutAttempt.system_status.in_(_NON_TERMINAL_STATUSES))
        .group_by(BinancePayoutAttempt.system_status)
    ).all()
    for status, count in rows:
        status_counts[status] = count

    # Recent non-terminal attempts (last 10)
    recent = list(
        db.scalars(
            select(BinancePayoutAttempt)
            .where(BinancePayoutAttempt.system_status.in_(_NON_TERMINAL_STATUSES))
            .order_by(BinancePayoutAttempt.created_at.desc())
            .limit(10)
        )
    )

    return {
        "payout_configured":   settings.binance_payout_is_configured(),
        "payout_enabled":      settings.binance_payout_enabled,
        "fee_policy_verified": settings.binance_payout_fee_policy_verified,
        "fee_buffer_pct":      settings.binance_payout_fee_buffer_pct,
        "fee_buffer_usdt":     settings.binance_payout_fee_buffer_usdt,
        "max_query_attempts":  settings.binance_payout_max_query_attempts,
        "pending_attempts":    status_counts.get("PENDING", 0),
        "unknown_attempts":    status_counts.get("UNKNOWN", 0),
        "mrr_attempts":        status_counts.get("MANUAL_REVIEW_REQUIRED", 0),
        "recent_attempts": [
            {
                "id":            a.id,
                "order_id":      a.order_id,
                "system_status": a.system_status,
                "query_count":   a.query_attempt_count,
                "created_at":    a.created_at.isoformat(),
                "error_message": a.error_message,
            }
            for a in recent
        ],
    }


@router.post("/payout-attempts/{attempt_id}/resolve")
def admin_resolve_payout_attempt(
    attempt_id: int,
    resolution: str,    # query param: "SUCCESS" or "FAILED"
    note: str = "",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> dict:
    """Admin manual resolution of a MANUAL_REVIEW_REQUIRED payout attempt.

    Only MANUAL_REVIEW_REQUIRED attempts can be resolved this way.

    Args:
        attempt_id: BinancePayoutAttempt.id to resolve.
        resolution: Must be "SUCCESS" or "FAILED".
        note:       Optional rationale for the audit trail.

    Returns:
        Updated attempt summary.

    Security: Admin identity (email) is recorded in audit trail.
    """
    from ..services.binance_payout import BinancePayoutService
    from ..integrations.binance.exceptions import (
        BinancePayoutPreflightError,
        BinancePayoutStateError,
    )

    if resolution not in {"SUCCESS", "FAILED"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="resolution must be 'SUCCESS' or 'FAILED'",
        )

    try:
        payout_svc = BinancePayoutService(db, settings)
        attempt = payout_svc.admin_resolve(
            attempt_id=attempt_id,
            resolution=resolution,
            admin_identity=admin.email or str(admin.id),
            note=note,
        )
    except (BinancePayoutPreflightError, BinancePayoutStateError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    return {
        "attempt_id":       attempt.id,
        "order_id":         attempt.order_id,
        "system_status":    attempt.system_status,
        "resolution":       resolution,
        "admin_resolved_by": attempt.admin_resolved_by,
        "admin_resolved_at": (
            attempt.admin_resolved_at.isoformat()
            if attempt.admin_resolved_at else None
        ),
        "admin_resolution_note": attempt.admin_resolution_note,
    }


@router.post(
    "/prodseller/test",
    response_model=ProdSellerLiveFundingTestResponse,
    summary="Execute controlled ProdSeller live funding test",
)
async def admin_prodseller_live_funding_test(
    body: ProdSellerLiveFundingTestRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(require_superadmin),
) -> ProdSellerLiveFundingTestResponse:
    """Execute a single controlled manual live funding test for ProdSeller.

    Safety boundaries:
      - Superadmin authorization required.
      - Explicit confirmation string 'FUND_PRODSELLER' required.
      - Amount strictly capped: 0.10 <= amount <= PRODSELLER_LIVE_TEST_MAX_USDT (default 2.00).
      - Fail-closed if BINANCE_PAYOUT_ENABLED is False (unless dry_run=True).
      - Strict concurrency serialization via ProdSellerConversationLock (rejects concurrent with 409).
      - Writes write-ahead test Order and Reservation; NO customer checkout is touched.
      - Full audit trail recorded in admin_audit_logs.
    """
    admin_id = getattr(admin, "id", 0)
    admin_identifier = getattr(admin, "email", None) or getattr(admin, "username", "superadmin")

    try:
        result, funding_ref = await execute_controlled_live_test(
            db=db,
            settings=settings,
            admin_id=admin_id,
            amount_usdt=body.amount_usdt,
            confirmation=body.confirmation,
            dry_run=body.dry_run,
        )
    except ProdSellerConcurrencyError as exc:
        log_admin_audit(
            db=db,
            action="PRODSELLER_LIVE_FUNDING_TEST_REJECTED",
            admin_user_id=admin_id if admin_id > 0 else None,
            resource_type="funding_test",
            resource_id="preflight_conflict",
            details={
                "operator": admin_identifier,
                "amount_usdt": str(body.amount_usdt),
                "dry_run": body.dry_run,
                "error": str(exc),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    except BinancePayoutNotConfiguredError as exc:
        err_msg = str(exc)
        log_admin_audit(
            db=db,
            action="PRODSELLER_LIVE_FUNDING_TEST_REJECTED",
            admin_user_id=admin_id if admin_id > 0 else None,
            resource_type="funding_test",
            resource_id="preflight_binance_disabled",
            details={
                "operator": admin_identifier,
                "amount_usdt": str(body.amount_usdt),
                "dry_run": body.dry_run,
                "error": err_msg,
            },
        )
        # If disabled kill-switch, return 412 Precondition Failed, else 400 Bad Request
        status_code = (
            status.HTTP_412_PRECONDITION_FAILED
            if "BINANCE_PAYOUT_ENABLED=False" in err_msg or not settings.binance_payout_enabled
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=status_code, detail=err_msg)
    except (ValueError, ProdSellerConfigError) as exc:
        log_admin_audit(
            db=db,
            action="PRODSELLER_LIVE_FUNDING_TEST_REJECTED",
            admin_user_id=admin_id if admin_id > 0 else None,
            resource_type="funding_test",
            resource_id="preflight_failed",
            details={
                "operator": admin_identifier,
                "amount_usdt": str(body.amount_usdt),
                "dry_run": body.dry_run,
                "error": str(exc),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except Exception as exc:
        logger.error("admin_prodseller_live_funding_test unexpected failure: %s", exc, exc_info=True)
        log_admin_audit(
            db=db,
            action="PRODSELLER_LIVE_FUNDING_TEST_ERROR",
            admin_user_id=admin_id if admin_id > 0 else None,
            resource_type="funding_test",
            resource_id="error",
            details={
                "operator": admin_identifier,
                "amount_usdt": str(body.amount_usdt),
                "dry_run": body.dry_run,
                "error": str(exc),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Controlled funding test failed: {exc}",
        )

    # Build safe audit record and response
    dynamic_uid_masked = mask_uid(result.dynamic_uid) if result.dynamic_uid else None
    binance_order_id_masked = mask_uid(result.binance_order_id) if result.binance_order_id else None

    # Determine balance verification status label
    if result.outcome == ProdSellerFundingOutcome.BALANCE_VERIFIED:
        balance_verification = "VERIFIED"
    elif result.outcome in (
        ProdSellerFundingOutcome.BALANCE_MISMATCH,
        ProdSellerFundingOutcome.VERIFICATION_TIMEOUT,
    ):
        balance_verification = "MANUAL_REVIEW"
    elif result.is_dry_run:
        balance_verification = "DRY_RUN"
    else:
        balance_verification = "NOT_REACHED"

    log_admin_audit(
        db=db,
        action="PRODSELLER_LIVE_FUNDING_TEST",
        admin_user_id=admin_id if admin_id > 0 else None,
        resource_type="funding_test",
        resource_id=funding_ref,
        details={
            "operator": admin_identifier,
            "amount_usdt": str(result.amount_usdt),
            "status": result.outcome.value,
            "dynamic_uid_masked": dynamic_uid_masked,
            "payout_attempt_id": result.attempt_id,
            "binance_order_id_masked": binance_order_id_masked,
            "prodseller_telegram_submitted": result.telegram_submitted,
            "prodseller_deposit_approved": result.telegram_approved,
            "credited_amount": str(result.credited_amount) if result.credited_amount is not None else None,
            "reported_balance": str(result.reported_balance) if result.reported_balance is not None else None,
            "rest_verified_balance": str(result.rest_verified_balance) if result.rest_verified_balance is not None else None,
            "balance_verification": balance_verification,
            "is_dry_run": result.is_dry_run,
            "error_message": result.error_message,
        },
    )

    return ProdSellerLiveFundingTestResponse(
        funding_reference=funding_ref,
        status=result.outcome.value,
        provider="prodseller",
        amount_usdt=result.amount_usdt,
        dynamic_uid_masked=dynamic_uid_masked,
        payout_attempt_id=result.attempt_id,
        binance_order_id_masked=binance_order_id_masked,
        prodseller_telegram_submitted=result.telegram_submitted,
        prodseller_deposit_approved=result.telegram_approved,
        credited_amount=result.credited_amount,
        reported_balance=result.reported_balance,
        rest_verified_balance=result.rest_verified_balance,
        balance_verification=balance_verification,
        error_message=result.error_message,
        is_dry_run=result.is_dry_run,
        details=result.details or {},
    )


