from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from ..security import extract_client_ip as _get_client_ip
from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminUser, Product
from ..pricing import money
from ..schemas import (
    AdminPaymentMethodsSettingsResponse,
    AdminPaymentMethodsSettingsUpdateRequest,
    AdminProductPriceBreakdownResponse,
    AdminProductPriceOverrideRequest,
    AdminPricingSettingsResponse,
    AdminPricingSettingsUpdateRequest,
)
from ..services.admin_audit import log_admin_audit
from ..services.catalog import CatalogService
from ..services.pricing_settings_service import PricingSettingsService
from ..services.payment_methods_settings_service import PaymentMethodsSettingsService

router = APIRouter(prefix="/api/v1/admin/pricing", tags=["Admin Pricing"])




@router.get("/settings", response_model=AdminPricingSettingsResponse, summary="Get effective global pricing settings")
def get_pricing_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminPricingSettingsResponse:
    """Return the currently active global pricing settings.

    Source will be 'database' if admin has configured via the Telegram or API,
    otherwise 'env_defaults' (from .env / Settings).
    """
    svc = PricingSettingsService(db)
    row = svc.get_current()
    effective = svc.get_effective(settings)
    effective_fx = svc.get_effective_fx_rate(settings)
    payment_methods = PaymentMethodsSettingsService(db).get_effective(settings)

    return AdminPricingSettingsResponse(
        default_markup_percent=effective.markup_value,
        min_profit_egp=effective.min_profit,
        estimated_gateway_fee_percent=effective.gateway_fee_percent,
        risk_reserve_egp=effective.risk_reserve,
        source=effective.source,
        updated_at=row.updated_at if row else None,
        updated_by=row.updated_by if row else None,
        manual_usd_to_egp_rate=row.manual_usd_to_egp_rate if row else None,
        live_usd_to_egp_rate=row.live_usd_to_egp_rate if row else None,
        rate_mode=row.rate_mode if row else "MANUAL",
        admin_spread_egp=row.admin_spread_egp if (row and row.admin_spread_egp is not None) else Decimal("0.00"),
        effective_usd_to_egp_rate=effective_fx,
        live_rate_updated_at=row.live_rate_updated_at if row else None,
        live_rate_source=row.live_rate_source if row else None,
        cryptobot_enabled=payment_methods.cryptobot_enabled,
        cryptobot_configured=payment_methods.cryptobot_configured,
        cryptobot_network=settings.cryptobot_network,
        sha7nawy_enabled=payment_methods.sha7nawy_enabled,
        sha7nawy_configured=payment_methods.sha7nawy_configured,
        sha7nawy_active=payment_methods.sha7nawy_active,
        cryptobot_active=payment_methods.cryptobot_active,
        cryptobot_master_enabled=payment_methods.cryptobot_master_enabled,
    )


@router.patch("/settings", response_model=AdminPricingSettingsResponse, summary="Update global pricing settings")
def update_pricing_settings(
    body: AdminPricingSettingsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminPricingSettingsResponse:
    """Update one or more global pricing parameters.

    Reuses PricingSettingsService which validates numeric bounds and
    records a legacy AuditLog entry per changed field.
    """
    fx_fields = [body.manual_usd_to_egp_rate, body.rate_mode, body.admin_spread_egp]
    pricing_fields = [body.markup_percent, body.min_profit_egp, body.gateway_fee_percent, body.risk_reserve_egp]
    if all(v is None for v in pricing_fields + fx_fields):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one pricing field must be provided.",
        )

    svc = PricingSettingsService(db)
    # Snapshot effective state before update (for audit log)
    old_effective = svc.get_effective(settings)

    # Validate individual fields via service validation rules
    try:
        row = svc.update(
            admin_telegram_id=admin.id if admin.id else 0,
            markup_percent=body.markup_percent,
            min_profit_egp=body.min_profit_egp,
            gateway_fee_percent=body.gateway_fee_percent,
            risk_reserve_egp=body.risk_reserve_egp,
            manual_usd_to_egp_rate=body.manual_usd_to_egp_rate,
            rate_mode=body.rate_mode,
            admin_spread_egp=body.admin_spread_egp,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": "VALIDATION_ERROR", "message": str(exc)},
        )

    new_effective = svc.get_effective(settings)
    effective_fx = svc.get_effective_fx_rate(settings)
    payment_methods = PaymentMethodsSettingsService(db).get_effective(settings)

    # Phase 1 admin audit log (in addition to the legacy AuditLog from PricingSettingsService)
    log_admin_audit(
        db=db,
        action="PRICING_SETTINGS_UPDATED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="pricing_settings",
        resource_id="1",
        details={
            "before": {
                "markup_percent": str(old_effective.markup_value),
                "min_profit_egp": str(old_effective.min_profit),
                "gateway_fee_percent": str(old_effective.gateway_fee_percent),
                "risk_reserve_egp": str(old_effective.risk_reserve),
            },
            "after": {
                "markup_percent": str(new_effective.markup_value),
                "min_profit_egp": str(new_effective.min_profit),
                "gateway_fee_percent": str(new_effective.gateway_fee_percent),
                "risk_reserve_egp": str(new_effective.risk_reserve),
            },
        },
        ip_address=_get_client_ip(request),
    )

    return AdminPricingSettingsResponse(
        default_markup_percent=new_effective.markup_value,
        min_profit_egp=new_effective.min_profit,
        estimated_gateway_fee_percent=new_effective.gateway_fee_percent,
        risk_reserve_egp=new_effective.risk_reserve,
        source=new_effective.source,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        manual_usd_to_egp_rate=row.manual_usd_to_egp_rate,
        live_usd_to_egp_rate=row.live_usd_to_egp_rate,
        rate_mode=row.rate_mode,
        admin_spread_egp=row.admin_spread_egp if row.admin_spread_egp is not None else Decimal("0.00"),
        effective_usd_to_egp_rate=effective_fx,
        live_rate_updated_at=row.live_rate_updated_at,
        live_rate_source=row.live_rate_source,
        cryptobot_enabled=payment_methods.cryptobot_enabled,
        cryptobot_configured=payment_methods.cryptobot_configured,
        cryptobot_network=settings.cryptobot_network,
        sha7nawy_enabled=payment_methods.sha7nawy_enabled,
        sha7nawy_configured=payment_methods.sha7nawy_configured,
        sha7nawy_active=payment_methods.sha7nawy_active,
        cryptobot_active=payment_methods.cryptobot_active,
        cryptobot_master_enabled=payment_methods.cryptobot_master_enabled,
    )


@router.post("/settings/refresh-fx", response_model=AdminPricingSettingsResponse, summary="Refresh live USD/EGP FX rate")
def refresh_pricing_fx(
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminPricingSettingsResponse:
    from ..services.exchange_rate_service import ExchangeRateService
    fx_svc = ExchangeRateService(db, settings)
    try:
        refreshed_rate = fx_svc.refresh_live_rate(admin_telegram_id=admin.id if admin.id else 0)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"error": "FX_REFRESH_FAILED", "message": str(exc)},
        )
    return get_pricing_settings(db=db, admin=admin, settings=settings)


@router.post("/settings/reset", status_code=status.HTTP_200_OK, summary="Reset pricing settings to .env defaults")
def reset_pricing_settings(
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminPricingSettingsResponse:
    """Delete the database pricing settings row, reverting to .env defaults.

    The legacy PricingSettingsService.reset_to_env_defaults() handles the
    deletion and writes a legacy AuditLog entry. This endpoint additionally
    records a Phase 1 AdminAuditLog entry.
    """
    svc = PricingSettingsService(db)
    old_effective = svc.get_effective(settings)

    svc.reset_to_env_defaults(admin_telegram_id=admin.id if admin.id else 0)

    new_effective = svc.get_effective(settings)
    payment_methods = PaymentMethodsSettingsService(db).get_effective(settings)

    log_admin_audit(
        db=db,
        action="PRICING_SETTINGS_RESET",
        admin_user_id=admin.id if admin.id else None,
        resource_type="pricing_settings",
        resource_id="1",
        details={
            "before_source": old_effective.source,
            "reverted_to": "env_defaults",
        },
        ip_address=_get_client_ip(request),
    )

    return AdminPricingSettingsResponse(
        default_markup_percent=new_effective.markup_value,
        min_profit_egp=new_effective.min_profit,
        estimated_gateway_fee_percent=new_effective.gateway_fee_percent,
        risk_reserve_egp=new_effective.risk_reserve,
        source=new_effective.source,
        updated_at=None,
        updated_by=None,
        manual_usd_to_egp_rate=None,
        live_usd_to_egp_rate=None,
        rate_mode="MANUAL",
        admin_spread_egp=Decimal("0.00"),
        effective_usd_to_egp_rate=None,
        live_rate_updated_at=None,
        live_rate_source=None,
        cryptobot_enabled=payment_methods.cryptobot_enabled,
        cryptobot_configured=payment_methods.cryptobot_configured,
        cryptobot_network=settings.cryptobot_network,
        sha7nawy_enabled=payment_methods.sha7nawy_enabled,
        sha7nawy_configured=payment_methods.sha7nawy_configured,
        sha7nawy_active=payment_methods.sha7nawy_active,
        cryptobot_active=payment_methods.cryptobot_active,
        cryptobot_master_enabled=payment_methods.cryptobot_master_enabled,
    )


@router.patch(
    "/settings/payment-methods",
    response_model=AdminPaymentMethodsSettingsResponse,
    summary="Enable or disable customer payment methods",
)
def update_payment_method_settings(
    body: AdminPaymentMethodsSettingsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminPaymentMethodsSettingsResponse:
    if body.sha7nawy_enabled is None and body.cryptobot_enabled is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one payment method setting must be provided.",
        )

    svc = PaymentMethodsSettingsService(db)
    before = svc.get_effective(settings)
    row = svc.update(
        settings=settings,
        updated_by=str(admin.id if admin.id else "system"),
        sha7nawy_enabled=body.sha7nawy_enabled,
        cryptobot_enabled=body.cryptobot_enabled,
    )
    after = svc.get_effective(settings)

    log_admin_audit(
        db=db,
        action="PAYMENT_METHOD_SETTINGS_UPDATED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="payment_methods_settings",
        resource_id="1",
        details={
            "before": {
                "sha7nawy_enabled": before.sha7nawy_enabled,
                "cryptobot_enabled": before.cryptobot_enabled,
            },
            "after": {
                "sha7nawy_enabled": after.sha7nawy_enabled,
                "cryptobot_enabled": after.cryptobot_enabled,
            },
        },
        ip_address=_get_client_ip(request),
    )

    return AdminPaymentMethodsSettingsResponse(
        sha7nawy_enabled=after.sha7nawy_enabled,
        sha7nawy_configured=after.sha7nawy_configured,
        sha7nawy_active=after.sha7nawy_active,
        cryptobot_enabled=after.cryptobot_enabled,
        cryptobot_configured=after.cryptobot_configured,
        cryptobot_active=after.cryptobot_active,
        cryptobot_master_enabled=after.cryptobot_master_enabled,
        cryptobot_network=settings.cryptobot_network,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


@router.get("/products/{product_id}", response_model=AdminProductPriceBreakdownResponse, summary="Get pricing breakdown for a product")
def get_product_pricing(
    product_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductPriceBreakdownResponse:
    """Return the full pricing breakdown including profit, fee, reserve, and override status."""
    catalog_svc = CatalogService(db, settings=settings)
    try:
        breakdown = catalog_svc.get_price_breakdown_for_admin(product_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return AdminProductPriceBreakdownResponse(**breakdown)


@router.patch("/products/{product_id}", response_model=AdminProductPriceBreakdownResponse, summary="Set or clear product price override")
def set_product_price_override(
    product_id: int,
    body: AdminProductPriceOverrideRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductPriceBreakdownResponse:
    """The ONLY authoritative endpoint for changing a product selling price.

    - Set override_price_egp to a value to apply a manual override.
    - Set override_price_egp to null to clear the override and revert to the
      pricing-engine suggested price.
    - Set manual_usdt_price to override USDT price for CryptoBot checkout.

    The backend validates profitability using the canonical pricing formula
    (supplier_cost + gateway_fee + risk_reserve + min_profit <= override_price).
    Unprofitable prices are rejected with 422 MINIMUM_PROFIT_VIOLATION.
    """
    catalog_svc = CatalogService(db, settings=settings)

    # Fetch old price for audit log
    old_breakdown = None
    try:
        old_breakdown = catalog_svc.get_price_breakdown_for_admin(product_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    old_price = old_breakdown.get("final_customer_price_egp")

    prod = db.get(Product, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Product {product_id} not found")

    if body.clear_manual_usdt_price:
        prod.manual_usdt_price = None
        db.commit()
    elif body.manual_usdt_price is not None:
        prod.manual_usdt_price = money(body.manual_usdt_price)
        db.commit()

    if "override_price_egp" in body.model_fields_set:
        if body.override_price_egp is None:
            # Clear override
            try:
                catalog_svc.clear_price_override(product_id)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        else:
            # Set override — validates profitability server-side
            try:
                _product, _bd = catalog_svc.set_price_override(product_id, money(body.override_price_egp))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "error": "MINIMUM_PROFIT_VIOLATION",
                        "message": str(exc),
                    },
                )

    new_breakdown = catalog_svc.get_price_breakdown_for_admin(product_id)
    new_price = new_breakdown.get("final_customer_price_egp")

    log_admin_audit(
        db=db,
        action="PRODUCT_PRICE_CHANGED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="product",
        resource_id=str(product_id),
        details={
            "product_id": product_id,
            "product_name": new_breakdown.get("product_name"),
            "old_price": str(old_price) if old_price is not None else None,
            "new_price": str(new_price) if new_price is not None else None,
            "override_active": new_breakdown.get("override_active"),
        },
        ip_address=_get_client_ip(request),
    )

    # Automatic broadcast draft for price drops
    if old_price is not None and new_price is not None and Decimal(str(new_price)) < Decimal(str(old_price)):
        try:
            from ..models import Product as _Product
            from ..services.broadcast_draft_service import BroadcastDraftService
            prod = db.get(_Product, product_id)
            if prod:
                bds = BroadcastDraftService(db, settings=settings)
                bds.on_price_changed(prod, old_price=Decimal(str(old_price)), new_price=Decimal(str(new_price)))
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Failed to trigger PRICE_DROP broadcast draft for product %s: %s", product_id, exc)

    return AdminProductPriceBreakdownResponse(**new_breakdown)
