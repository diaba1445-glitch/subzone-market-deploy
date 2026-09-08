from __future__ import annotations

import math
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminUser, Category, CatalogChange, Order, Product, Provider, ResourceProduct
from ..pricing import money, calculate_price
from ..schemas import (
    AdminProductBatchReorderRequest,
    AdminProductCreateRequest,
    AdminProductDetailResponse,
    AdminProductListItem,
    AdminProductListResponse,
    AdminProductSingleReorderRequest,
    AdminProductUpdateRequest,
)
from ..services.admin_audit import log_admin_audit
from ..services.catalog import CatalogService

router = APIRouter(prefix="/api/v1/admin/products", tags=["Admin Products"])

# Safe allowlist of sortable columns to prevent SQL injection
_SORT_FIELDS: dict[str, object] = {
    "display_order": Product.display_order,
    "id": Product.id,
    "name": Product.name,
    "customer_price": Product.customer_price,
    "created_at": Product.created_at,
    "updated_at": Product.updated_at,
}


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _extract_stock(p: Product) -> int | None:
    meta = p.product_metadata or {}
    if not isinstance(meta, dict):
        return None
    raw = meta.get("supplier_raw")
    if isinstance(raw, dict) and raw.get("stock") is not None:
        try:
            return int(raw["stock"])
        except (ValueError, TypeError):
            pass
    if meta.get("supplier_stock") is not None:
        try:
            return int(meta["supplier_stock"])
        except (ValueError, TypeError):
            pass
    return None


@router.get("", response_model=AdminProductListResponse, summary="List all products (paginated, searchable, filterable)")
def list_products(
    # Pagination
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    # Search
    search: str | None = Query(default=None, description="Search name, custom_name, or supplier_product_id"),
    # Filters
    category_id: int | None = Query(default=None),
    provider_id: int | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    store_visible: bool | None = Query(default=None),
    availability: bool | None = Query(default=None),
    # Sorting
    sort_by: str = Query(default="display_order", description="Sort field"),
    sort_dir: str = Query(default="asc", description="asc or desc"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminProductListResponse:
    """List products with optional search, filter, sort, and pagination."""
    sort_col = _SORT_FIELDS.get(sort_by, Product.display_order)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()

    q = select(Product)

    if search:
        pattern = f"%{search}%"
        q = q.where(
            or_(
                Product.name.ilike(pattern),
                Product.custom_name.ilike(pattern),
                Product.supplier_product_id.ilike(pattern),
            )
        )
    if category_id is not None:
        q = q.where(Product.category_id == category_id)
    if provider_id is not None:
        q = q.where(Product.provider_id == provider_id)
    if is_active is not None:
        q = q.where(Product.is_active.is_(is_active))
    if store_visible is not None:
        q = q.where(Product.store_visible.is_(store_visible))
    if availability is not None:
        q = q.where(Product.availability.is_(availability))

    total = db.scalar(select(func.count()).select_from(q.subquery()))
    total = total or 0
    pages = math.ceil(total / page_size) if total > 0 else 1
    offset = (page - 1) * page_size

    products = list(db.scalars(q.order_by(order_expr, Product.id.asc()).offset(offset).limit(page_size)))

    # Global active stock counts for KPI badges
    available_count = db.scalar(
        select(func.count()).select_from(Product).where(Product.is_active.is_(True), Product.availability.is_(True))
    ) or 0
    out_of_stock_count = db.scalar(
        select(func.count()).select_from(Product).where(Product.is_active.is_(True), Product.availability.is_(False))
    ) or 0

    items = []
    for p in products:
        item = AdminProductListItem.model_validate(p)
        item.stock = _extract_stock(p)
        items.append(item)

    return AdminProductListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
        available_count=available_count,
        out_of_stock_count=out_of_stock_count,
    )


@router.get("/{product_id}", response_model=AdminProductDetailResponse, summary="Get product detail with pricing breakdown")
def get_product(
    product_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductDetailResponse:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    try:
        breakdown = CatalogService(db, settings=settings).get_price_breakdown_for_admin(product_id)
    except Exception:
        breakdown = None

    resp = AdminProductDetailResponse.model_validate(product)
    resp = resp.model_copy(update={"pricing_breakdown": breakdown})
    return resp


@router.post("", response_model=AdminProductDetailResponse, status_code=status.HTTP_201_CREATED, summary="Create a new product (manual/custom offerings)")
def create_product(
    body: AdminProductCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductDetailResponse:
    """Create a new product for manual/custom offerings.

    Catalog Decoupling Safety:
    - If provider_id AND supplier_product_id are both supplied, verify that no
      pending/unapproved CatalogChange with change_type=NEW_PRODUCT exists for
      this (provider_id, supplier_product_id) pair. This prevents bypassing the
      supplier approval workflow.
    """
    # Validate category
    if body.category_id is not None:
        if db.get(Category, body.category_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")

    # Validate provider
    if body.provider_id is not None:
        if db.get(Provider, body.provider_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found")

    # CATALOG DECOUPLING GUARD â€” do not bypass pending supplier proposals
    if body.provider_id is not None and body.supplier_product_id:
        pending = db.scalar(
            select(CatalogChange).where(
                CatalogChange.provider_id == body.provider_id,
                CatalogChange.supplier_product_id == body.supplier_product_id,
                CatalogChange.change_type == "NEW_PRODUCT",
                CatalogChange.status == "PENDING",
            )
        )
        if pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "CATALOG_CHANGE_PENDING",
                    "message": (
                        "A pending supplier catalog proposal exists for this "
                        "provider/supplier product ID combination. "
                        "Approve or reject the pending catalog change instead of "
                        "creating a product directly."
                    ),
                    "catalog_change_id": pending.id,
                },
            )

        # Also check for an existing ResourceProduct â€” do not silently duplicate
        existing_rp = db.scalar(
            select(ResourceProduct).where(
                ResourceProduct.provider_id == body.provider_id,
                ResourceProduct.supplier_product_id == body.supplier_product_id,
                ResourceProduct.product_id.is_(None),
            )
        )
        if existing_rp is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "SUPPLIER_RESOURCE_EXISTS",
                    "message": (
                        "A ResourceProduct record exists for this supplier product "
                        "that has not yet been approved. Use the catalog approval "
                        "workflow to publish it to the customer catalog."
                    ),
                },
            )

    # Duplicate check for (provider_id, supplier_product_id)
    if body.provider_id is not None and body.supplier_product_id:
        dup = db.scalar(
            select(Product).where(
                Product.provider_id == body.provider_id,
                Product.supplier_product_id == body.supplier_product_id,
            )
        )
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "DUPLICATE_PRODUCT",
                    "message": "A product already exists for this provider/supplier product ID combination.",
                    "existing_product_id": dup.id,
                },
            )

    # Resolve provider_id to default if not supplied
    provider_id = body.provider_id
    if provider_id is None:
        # Use the default provider (id=1, InsightX) if exists, else get any active provider
        from ..models import Provider as _Provider
        first_prov = db.scalar(select(_Provider).order_by(_Provider.id.asc()))
        provider_id = first_prov.id if first_prov else 1

    # Unique supplier_product_id for manual products
    supplier_product_id = body.supplier_product_id or f"manual-{admin.id}-{func.now()}"
    if not body.supplier_product_id:
        import secrets
        supplier_product_id = f"manual-{secrets.token_hex(8)}"

    # Determine display_order
    max_order = db.scalar(select(func.max(Product.display_order))) or 0

    # NOTE: Profitability validation is intentionally NOT enforced at creation time.
    # Admins may create products with any customer_price > 0.
    # The pricing breakdown endpoint surfaces profitability for visibility.
    # Price override enforcement (minimum profit) lives in set_price_override.

    product = Product(
        provider_id=provider_id,
        supplier_product_id=supplier_product_id,
        name=body.name,
        custom_name=body.custom_name,
        description=body.description,
        category_id=body.category_id,
        supplier_cost=money(body.supplier_cost),
        customer_price=money(body.customer_price),
        suggested_price=money(body.customer_price),
        currency=body.currency,
        availability=True,
        store_visible=body.store_visible,
        display_order=max_order + 10,
        is_active=body.is_active,
        duration=body.duration,
        delivery_type=body.delivery_type,
        product_metadata={},
    )
    db.add(product)
    db.commit()
    db.refresh(product)

    log_admin_audit(
        db=db,
        action="PRODUCT_CREATED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="product",
        resource_id=str(product.id),
        details={
            "name": product.name,
            "supplier_product_id": product.supplier_product_id,
            "provider_id": product.provider_id,
            "customer_price": str(product.customer_price),
            "supplier_cost": str(product.supplier_cost),
        },
        ip_address=_get_client_ip(request),
    )

    return AdminProductDetailResponse.model_validate(product)


@router.patch("/reorder", status_code=status.HTTP_200_OK, summary="Batch reorder products by updating display_order")
def batch_reorder_products(
    body: AdminProductBatchReorderRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict:
    """Atomically update display_order for multiple products.

    All product IDs must exist. If any ID is invalid, the entire operation
    is rejected to avoid partial state.
    """
    ids = [item.id for item in body.items]

    # Duplicate IDs check
    if len(ids) != len(set(ids)):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Duplicate product IDs in reorder request")

    # Verify all IDs exist
    found = list(db.scalars(select(Product.id).where(Product.id.in_(ids))))
    missing = set(ids) - set(found)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product IDs not found: {sorted(missing)}",
        )

    # Apply atomically
    for item in body.items:
        product = db.get(Product, item.id)
        if product:
            product.display_order = item.display_order
    db.commit()

    log_admin_audit(
        db=db,
        action="PRODUCT_REORDERED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="product",
        resource_id="batch",
        details={"item_count": len(body.items), "ids": ids},
        ip_address=_get_client_ip(request),
    )
    return {"reordered": len(body.items)}


@router.patch("/{product_id}/reorder", status_code=status.HTTP_200_OK, summary="Move single product to a specific display position")
def reorder_single_product(
    product_id: int,
    body: AdminProductSingleReorderRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Move product to 1-based `new_position` in the canonical store catalog order."""
    catalog_svc = CatalogService(db, settings=settings)
    try:
        target, updated = catalog_svc.reorder_product(
            product_id=product_id,
            new_position=body.new_position,
            admin_telegram_id=admin.telegram_user_id,
            provider_id=body.provider_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    log_admin_audit(
        db=db,
        action="PRODUCT_POSITION_CHANGED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="product",
        resource_id=str(product_id),
        details={
            "new_position": body.new_position,
            "provider_id": body.provider_id,
            "new_display_order": target.display_order,
            "total_reordered": len(updated),
        },
        ip_address=_get_client_ip(request),
    )

    return {
        "product_id": target.id,
        "new_position": body.new_position,
        "display_order": target.display_order,
        "total_items": len(updated),
    }


@router.patch("/{product_id}", response_model=AdminProductDetailResponse, summary="Update non-price product fields")
def update_product(
    product_id: int,
    body: AdminProductUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductDetailResponse:
    """Partially update product metadata, visibility, category, or display order.

    Price overrides are intentionally excluded â€” use PATCH /admin/pricing/products/{id}.
    """
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    catalog_svc = CatalogService(db, settings=settings)
    changes: dict = {}

    # Name override / reset
    if body.reset_custom_name:
        old_name = product.custom_name
        catalog_svc.reset_product_name(product_id, admin_telegram_id=None)
        db.refresh(product)
        changes["custom_name_reset"] = {"from": old_name, "to": None}
    elif body.custom_name is not None:
        old_name = product.custom_name
        catalog_svc.rename_product(product_id, body.custom_name, admin_telegram_id=None)
        db.refresh(product)
        changes["custom_name"] = {"from": old_name, "to": body.custom_name}

    # Visibility
    if body.store_visible is not None and body.store_visible != product.store_visible:
        old_vis = product.store_visible
        catalog_svc.set_product_visibility(product_id, body.store_visible, admin_telegram_id=None)
        db.refresh(product)
        changes["store_visible"] = {"from": old_vis, "to": body.store_visible}

    # Category change
    if body.category_id is not None and body.category_id != product.category_id:
        if db.get(Category, body.category_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")
        old_cat = product.category_id
        product.category_id = body.category_id
        changes["category_id"] = {"from": old_cat, "to": body.category_id}

    # Active state
    if body.is_active is not None and body.is_active != product.is_active:
        old_active = product.is_active
        product.is_active = body.is_active
        changes["is_active"] = {"from": old_active, "to": body.is_active}

    # Description
    if body.description is not None:
        product.description = body.description
        changes["description_updated"] = True

    # Display order
    if body.display_order is not None and body.display_order != product.display_order:
        old_order = product.display_order
        product.display_order = body.display_order
        changes["display_order"] = {"from": old_order, "to": body.display_order}

    db.commit()
    db.refresh(product)

    if changes:
        log_admin_audit(
            db=db,
            action="PRODUCT_UPDATED",
            admin_user_id=admin.id if admin.id else None,
            resource_type="product",
            resource_id=str(product_id),
            details={"product_id": product_id, "changes": changes},
            ip_address=_get_client_ip(request),
        )

    return AdminProductDetailResponse.model_validate(product)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Archive a product (soft delete)")
def archive_product(
    product_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> None:
    """Safely archive a product by setting is_active=False and store_visible=False.

    Hard deletion is intentionally prohibited to preserve historical order,
    checkout, financial snapshot, and giveaway referential integrity.
    """
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    product.is_active = False
    product.store_visible = False
    db.commit()

    log_admin_audit(
        db=db,
        action="PRODUCT_ARCHIVED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="product",
        resource_id=str(product_id),
        details={"product_id": product_id, "product_name": product.name},
        ip_address=_get_client_ip(request),
    )

