"""app/admin/promocodes.py

Admin API endpoints for managing Promo Codes, Coupons, and Usage Ledgers.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, Category, Product, PromoCode, PromoCodeUsage, User
from ..pricing import money
from ..services.admin_audit import log_admin_audit
from ..services.promocode_service import PromoCodeService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/promocodes", tags=["Admin Promo Codes"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class PromoCodeItemSchema(BaseModel):
    id: int
    code: str
    description: str | None
    discount_type: str
    discount_value: float
    max_discount_amount: float | None
    min_order_amount: float
    max_uses: int | None
    max_uses_per_user: int
    used_count: int
    is_active: bool
    allow_below_cost: bool
    valid_from: datetime | None
    valid_until: datetime | None
    applicable_product_id: int | None
    applicable_product_name: str | None = None
    applicable_category_id: int | None
    applicable_category_name: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PromoCodeSummaryMetrics(BaseModel):
    total_codes: int
    active_codes: int
    total_redemptions: int
    total_discount_given: float


class PromoCodeListResponse(BaseModel):
    items: list[PromoCodeItemSchema]
    total: int
    page: int
    page_size: int
    total_pages: int
    metrics: PromoCodeSummaryMetrics


class PromoCodeUsageItem(BaseModel):
    id: int
    promocode_id: int
    user_id: int
    telegram_user_id: int | None = None
    telegram_username: str | None = None
    order_id: int | None
    internal_order_id: str | None = None
    discount_amount: float
    used_at: datetime


class PromoCodeUsageResponse(BaseModel):
    items: list[PromoCodeUsageItem]
    total: int
    page: int
    page_size: int


class PromoCodeCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=50)
    description: str | None = Field(None, max_length=255)
    discount_type: str = Field(..., pattern="^(PERCENTAGE|FIXED)$")
    discount_value: float = Field(..., gt=0)
    max_discount_amount: float | None = Field(None, gt=0)
    min_order_amount: float = Field(default=0.0, ge=0)
    max_uses: int | None = Field(None, ge=1)
    max_uses_per_user: int = Field(default=1, ge=1)
    is_active: bool = True
    allow_below_cost: bool = False
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    applicable_product_id: int | None = None
    applicable_category_id: int | None = None

    @field_validator("code")
    @classmethod
    def validate_code(cls, v: str) -> str:
        clean = v.strip().upper()
        if not clean or len(clean) < 2:
            raise ValueError("Code must be at least 2 characters.")
        if any(ch.isspace() for ch in clean):
            raise ValueError("Code cannot contain spaces.")
        return clean

    @field_validator("discount_value")
    @classmethod
    def validate_discount_value(cls, v: float, values: Any) -> float:
        return round(v, 2)


class PromoCodeUpdateRequest(BaseModel):
    description: str | None = Field(None, max_length=255)
    discount_type: str | None = Field(None, pattern="^(PERCENTAGE|FIXED)$")
    discount_value: float | None = Field(None, gt=0)
    max_discount_amount: float | None = Field(None, gt=0)
    min_order_amount: float | None = Field(None, ge=0)
    max_uses: int | None = None
    max_uses_per_user: int | None = Field(None, ge=1)
    is_active: bool | None = None
    allow_below_cost: bool | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    applicable_product_id: int | None = None
    applicable_category_id: int | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=PromoCodeListResponse, summary="List promo codes with search & metrics")
def list_promocodes(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    discount_type: str | None = None,
    is_active: bool | None = None,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PromoCodeListResponse:
    promosvc = PromoCodeService(db)
    items, total = promosvc.list_promocodes(
        page=page,
        page_size=page_size,
        search=search,
        discount_type=discount_type,
        is_active=is_active,
    )
    metrics_dict = promosvc.get_summary_metrics()

    # Enrich item schema with product and category display names
    out_items: list[PromoCodeItemSchema] = []
    for item in items:
        prod_name = None
        cat_name = None
        if item.applicable_product_id:
            p = db.get(Product, item.applicable_product_id)
            if p:
                prod_name = p.display_name
        if item.applicable_category_id:
            c = db.get(Category, item.applicable_category_id)
            if c:
                cat_name = c.name

        out_items.append(
            PromoCodeItemSchema(
                id=item.id,
                code=item.code,
                description=item.description,
                discount_type=item.discount_type,
                discount_value=float(item.discount_value),
                max_discount_amount=float(item.max_discount_amount) if item.max_discount_amount is not None else None,
                min_order_amount=float(item.min_order_amount),
                max_uses=item.max_uses,
                max_uses_per_user=item.max_uses_per_user,
                used_count=item.used_count,
                is_active=item.is_active,
                allow_below_cost=item.allow_below_cost,
                valid_from=item.valid_from,
                valid_until=item.valid_until,
                applicable_product_id=item.applicable_product_id,
                applicable_product_name=prod_name,
                applicable_category_id=item.applicable_category_id,
                applicable_category_name=cat_name,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
        )

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return PromoCodeListResponse(
        items=out_items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        metrics=PromoCodeSummaryMetrics(
            total_codes=metrics_dict["total_codes"],
            active_codes=metrics_dict["active_codes"],
            total_redemptions=metrics_dict["total_redemptions"],
            total_discount_given=float(metrics_dict["total_discount_given"]),
        ),
    )


@router.post("", response_model=PromoCodeItemSchema, status_code=status.HTTP_201_CREATED, summary="Create promo code")
def create_promocode(
    body: PromoCodeCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PromoCodeItemSchema:
    promosvc = PromoCodeService(db)
    try:
        pc = promosvc.create_promocode(
            code=body.code,
            discount_type=body.discount_type,
            discount_value=Decimal(str(body.discount_value)),
            description=body.description,
            max_discount_amount=Decimal(str(body.max_discount_amount)) if body.max_discount_amount is not None else None,
            min_order_amount=Decimal(str(body.min_order_amount)),
            max_uses=body.max_uses,
            max_uses_per_user=body.max_uses_per_user,
            is_active=body.is_active,
            allow_below_cost=body.allow_below_cost,
            valid_from=body.valid_from,
            valid_until=body.valid_until,
            applicable_product_id=body.applicable_product_id,
            applicable_category_id=body.applicable_category_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    log_admin_audit(
        db,
        action="PROMOCODE_CREATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="promocode",
        resource_id=str(pc.id),
        details={
            "code": pc.code,
            "type": pc.discount_type,
            "value": str(pc.discount_value),
            "allow_below_cost": pc.allow_below_cost,
        },
        ip_address=_get_client_ip(request),
    )

    return PromoCodeItemSchema.model_validate(pc)


@router.get("/{id}", response_model=PromoCodeItemSchema, summary="Get promo code by ID")
def get_promocode(
    id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PromoCodeItemSchema:
    promosvc = PromoCodeService(db)
    pc = promosvc.get_promocode(id)
    if not pc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promo code not found.")
    return PromoCodeItemSchema.model_validate(pc)


@router.put("/{id}", response_model=PromoCodeItemSchema, summary="Update promo code")
def update_promocode(
    id: int,
    body: PromoCodeUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PromoCodeItemSchema:
    promosvc = PromoCodeService(db)
    pc = promosvc.get_promocode(id)
    if not pc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promo code not found.")

    updates: dict[str, Any] = {}
    if body.description is not None:
        updates["description"] = body.description
    if body.discount_type is not None:
        updates["discount_type"] = body.discount_type
    if body.discount_value is not None:
        updates["discount_value"] = Decimal(str(body.discount_value))
    if body.max_discount_amount is not None:
        updates["max_discount_amount"] = Decimal(str(body.max_discount_amount))
    if body.min_order_amount is not None:
        updates["min_order_amount"] = Decimal(str(body.min_order_amount))
    if body.max_uses is not None:
        updates["max_uses"] = body.max_uses
    if body.max_uses_per_user is not None:
        updates["max_uses_per_user"] = body.max_uses_per_user
    if body.is_active is not None:
        updates["is_active"] = body.is_active
    if body.allow_below_cost is not None:
        updates["allow_below_cost"] = body.allow_below_cost
    if body.valid_from is not None:
        updates["valid_from"] = body.valid_from
    if body.valid_until is not None:
        updates["valid_until"] = body.valid_until
    if body.applicable_product_id is not None:
        updates["applicable_product_id"] = body.applicable_product_id
    if body.applicable_category_id is not None:
        updates["applicable_category_id"] = body.applicable_category_id

    try:
        updated_pc = promosvc.update_promocode(id, **updates)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    log_admin_audit(
        db,
        action="PROMOCODE_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="promocode",
        resource_id=str(id),
        details={"updated_fields": list(updates.keys())},
        ip_address=_get_client_ip(request),
    )

    return PromoCodeItemSchema.model_validate(updated_pc)


@router.delete("/{id}", summary="Delete or disable promo code")
def delete_promocode(
    id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    promosvc = PromoCodeService(db)
    pc = promosvc.get_promocode(id)
    if not pc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promo code not found.")

    deleted = promosvc.delete_promocode(id)

    log_admin_audit(
        db,
        action="PROMOCODE_DELETED" if deleted else "PROMOCODE_DEACTIVATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="promocode",
        resource_id=str(id),
        details={"permanently_deleted": deleted},
        ip_address=_get_client_ip(request),
    )

    return {
        "success": True,
        "action": "deleted" if deleted else "deactivated",
        "message": "Promo code permanently deleted." if deleted else "Promo code deactivated (has historical usages).",
    }


@router.get("/{id}/usages", response_model=PromoCodeUsageResponse, summary="Get promo code redemption history ledger")
def get_promocode_usages(
    id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PromoCodeUsageResponse:
    promosvc = PromoCodeService(db)
    pc = promosvc.get_promocode(id)
    if not pc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promo code not found.")

    usages, total = promosvc.get_promocode_usages(id, page=page, page_size=page_size)

    out_items: list[PromoCodeUsageItem] = []
    for u in usages:
        out_items.append(
            PromoCodeUsageItem(
                id=u.id,
                promocode_id=u.promocode_id,
                user_id=u.user_id,
                telegram_user_id=u.user.telegram_user_id if u.user else None,
                telegram_username=u.user.username if u.user else None,
                order_id=u.order_id,
                internal_order_id=u.order.internal_order_id if u.order else None,
                discount_amount=float(u.discount_amount),
                used_at=u.used_at,
            )
        )

    return PromoCodeUsageResponse(
        items=out_items,
        total=total,
        page=page,
        page_size=page_size,
    )
