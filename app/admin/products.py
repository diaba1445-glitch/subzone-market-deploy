from __future__ import annotations

from dataclasses import replace
import math
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from ..security import extract_client_ip as _get_client_ip
from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminUser, BroadcastDraft, Category, CatalogChange, Order, Product, ProductRoutingRule, Provider, ResourceProduct
from ..pricing import money, calculate_price
from ..schemas import (
    AdminProductBatchReorderRequest,
    AdminProductCreateRequest,
    AdminProductDetailResponse,
    AdminProductListItem,
    AdminProductListResponse,
    AdminProductMergeRequest,
    AdminProductRoutingDetailResponse,
    AdminProductRoutingUpdateRequest,
    AdminProductSingleReorderRequest,
    AdminProductUnmergeResponse,
    AdminProductUpdateRequest,
    AdminGroupingDiagnosticsOverviewResponse,
)
from ..services.admin_audit import log_admin_audit
from ..services.capacity import SupplierCapacityService, ProductCapacity
from ..services.catalog import CatalogService
from ..services.product_group_admin import ProductGroupAdminService
from ..services.product_group_monitoring import ProductGroupMonitoringService
from ..services.support_purchase import (
    support_provider_availability_by_product,
    support_purchase_is_available,
)
from ..services.provider_inventory import provider_stock_by_product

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




def _extract_stock(product: Product) -> int | None:
    """Safely extract integer stock count from product metadata across all providers."""
    meta = product.product_metadata or {}
    raw = meta.get("supplier_raw") or {}
    stock_val = meta.get("supplier_stock") if meta.get("supplier_stock") is not None else raw.get("stock")
    if stock_val is not None:
        try:
            return int(stock_val)
        except (ValueError, TypeError):
            pass
    return None


@router.get("", response_model=AdminProductListResponse, summary="List products with filters")
def list_products(
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=20, ge=1, le=100, description="Page size"),
    search: str | None = Query(default=None, description="Search by name, custom_name, or supplier_product_id"),
    category_id: int | None = Query(default=None),
    provider_id: int | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    store_visible: bool | None = Query(default=None),
    availability: bool | None = Query(default=None),
    purchasable_only: bool | None = Query(default=None, description="Filter by balance purchasable status"),
    is_featured: bool | None = Query(default=None, description="Filter by Today's Pick / featured status"),
    has_pending_approval: bool | None = Query(default=None, description="Filter by pending catalog change status"),
    # Sorting
    sort_by: str = Query(default="display_order", description="Sort field"),
    sort_dir: str = Query(default="asc", description="asc or desc"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminProductListResponse:
    """List products with optional search, filter, sort, and pagination."""
    sort_col = _SORT_FIELDS.get(sort_by, Product.display_order)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()

    # Pre-compute capacity and wallet balances for active products
    settings = get_settings()
    capacity_svc = SupplierCapacityService(db, settings)
    all_active_products = list(db.scalars(select(Product).where(Product.is_active.is_(True))))
    supplier_backed_products = [
        p for p in all_active_products
        if p.purchase_mode != "SUPPORT_ASSISTED" and p.fulfillment_source != "OWN_STOCK"
    ]
    active_capacities = capacity_svc.get_category_capacities(supplier_backed_products, allow_hidden=True)
    live_provider_stock: dict[int, int | None] = {}
    for product in supplier_backed_products:
        capacity = active_capacities.get(product.id)
        if product.is_master or capacity is None:
            continue
        if "fail-closed" not in (capacity.reason or "").lower():
            live_provider_stock[product.id] = capacity.supplier_stock

    from ..services.own_stock import available_stock_counts
    own_stock_counts = available_stock_counts(
        db,
        [p.id for p in all_active_products if p.fulfillment_source == "OWN_STOCK"],
    )
    support_products = [p for p in all_active_products if p.purchase_mode == "SUPPORT_ASSISTED"]
    support_provider_availability = support_provider_availability_by_product(db, support_products)

    for p in all_active_products:
        if p.fulfillment_source == "OWN_STOCK":
            quantity = own_stock_counts.get(p.id, 0)
            active_capacities[p.id] = ProductCapacity(
                product_id=p.id,
                product_name=p.name,
                supplier_product_id=p.supplier_product_id,
                supplier_cost_usdt=None,
                supplier_stock=quantity,
                supplier_available=quantity > 0,
                balance_usdt=Decimal("0"),
                balance_capacity=quantity,
                available_quantity=quantity,
                is_purchasable=quantity > 0,
                reason=None if quantity > 0 else "OWN_STOCK_EMPTY",
            )
            continue
        if p.purchase_mode == "SUPPORT_ASSISTED":
            support_available = (
                p.support_purchase_status == "AVAILABLE"
                and support_provider_availability.get(p.id, bool(p.availability))
            )
            quantity = 10 if support_available else 0
            active_capacities[p.id] = ProductCapacity(
                product_id=p.id,
                product_name=p.name,
                supplier_product_id=p.supplier_product_id,
                supplier_cost_usdt=None,
                supplier_stock=quantity,
                supplier_available=quantity > 0,
                balance_usdt=Decimal("0"),
                balance_capacity=quantity,
                available_quantity=quantity,
                is_purchasable=quantity > 0,
                reason=None if quantity > 0 else "SUPPORT_SOLD_OUT",
            )
            continue
        if p.stock_override is not None:
            override_val = max(0, p.stock_override)
            cap = active_capacities.get(p.id)
            if cap:
                active_capacities[p.id] = replace(
                    cap,
                    available_quantity=override_val,
                    supplier_stock=override_val,
                    supplier_available=override_val > 0,
                    is_purchasable=override_val > 0,
                )
            else:
                active_capacities[p.id] = ProductCapacity(
                    product_id=p.id,
                    product_name=p.name,
                    supplier_product_id=p.supplier_product_id,
                    supplier_cost_usdt=Decimal("0"),
                    supplier_stock=override_val,
                    supplier_available=override_val > 0,
                    balance_usdt=Decimal("999999"),
                    balance_capacity=override_val,
                    available_quantity=override_val,
                    is_purchasable=override_val > 0,
                )

    avail_ids = [
        pid for pid, c in active_capacities.items()
        if c.supplier_available and (c.supplier_stock is None or c.supplier_stock > 0)
    ]
    oos_ids = [
        pid for pid, c in active_capacities.items()
        if not c.supplier_available or (c.supplier_stock is not None and c.supplier_stock <= 0)
    ]
    purchasable_ids = [
        pid for pid, c in active_capacities.items()
        if c.is_purchasable
    ]

    available_count = len(avail_ids) if active_capacities else (
        db.scalar(select(func.count()).select_from(Product).where(Product.is_active.is_(True), Product.availability.is_(True))) or 0
    )
    out_of_stock_count = len(oos_ids) if active_capacities else (
        db.scalar(select(func.count()).select_from(Product).where(Product.is_active.is_(True), Product.availability.is_(False))) or 0
    )
    balance_purchasable_count = sum(
        1
        for product in supplier_backed_products
        if active_capacities.get(product.id) and active_capacities[product.id].is_purchasable
    )

    # Pre-compute Today's Pick / featured products
    featured_ids = [p.id for p in all_active_products if p.is_featured]
    featured_count = len(featured_ids)

    # Pre-compute pending catalog approvals per product
    pending_changes = list(
        db.scalars(select(CatalogChange).where(CatalogChange.status == "PENDING"))
    )
    all_products_lookup = list(db.execute(select(Product.id, Product.provider_id, Product.supplier_product_id)).all())
    prov_supp_to_pid = {
        (p_row[1], str(p_row[2])): p_row[0] for p_row in all_products_lookup
    }

    pending_counts_by_pid: dict[int, int] = {}
    pending_types_by_pid: dict[int, list[str]] = {}
    for ch in pending_changes:
        pid = ch.product_id
        if not pid:
            pid = prov_supp_to_pid.get((ch.provider_id, str(ch.supplier_product_id)))
        if pid:
            pending_counts_by_pid[pid] = pending_counts_by_pid.get(pid, 0) + 1
            types_list = pending_types_by_pid.setdefault(pid, [])
            if ch.change_type not in types_list:
                types_list.append(ch.change_type)

    pending_approvals_total = len(pending_changes)
    products_with_pending = [pid for pid, cnt in pending_counts_by_pid.items() if cnt > 0]

    provider_balances: dict[str, str] = {}
    snap_ix = capacity_svc.get_capacity_snapshot(provider_slug="insightx")
    if snap_ix and snap_ix.balance_usdt is not None:
        provider_balances["insightx"] = f"{snap_ix.balance_usdt:.2f} USDT"
    snap_res = capacity_svc.get_capacity_snapshot(provider_slug="reseller")
    if snap_res and snap_res.balance_usdt is not None:
        provider_balances["reseller"] = f"{snap_res.balance_usdt:.2f} EGP"
    snap_ps = capacity_svc.get_capacity_snapshot(provider_slug="prodseller")
    if snap_ps and snap_ps.balance_usdt is not None:
        provider_balances["prodseller"] = f"{snap_ps.balance_usdt:.2f} USDT"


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
        if active_capacities:
            if availability is True:
                q = q.where(Product.id.in_(avail_ids))
            else:
                q = q.where(or_(Product.id.in_(oos_ids), Product.is_active.is_(False)))
        else:
            q = q.where(Product.availability.is_(availability))
    if purchasable_only:
        q = q.where(Product.id.in_(purchasable_ids))
    if is_featured is not None:
        if is_featured:
            q = q.where(Product.id.in_(featured_ids))
        else:
            q = q.where(Product.id.not_in(featured_ids))
    if has_pending_approval is not None:
        if has_pending_approval:
            q = q.where(Product.id.in_(products_with_pending))
        else:
            q = q.where(Product.id.not_in(products_with_pending))

    total = db.scalar(select(func.count()).select_from(q.subquery()))
    total = total or 0
    pages = math.ceil(total / page_size) if total > 0 else 1
    offset = (page - 1) * page_size

    if sort_by == "display_order":
        # Visible products come first in storefront sequence; hidden/inactive products are placed at the bottom
        order_clauses = [
            Product.store_visible.desc(),
            Product.is_active.desc(),
            order_expr,
            Product.id.asc(),
        ]
        products = list(db.scalars(q.order_by(*order_clauses).offset(offset).limit(page_size)))
    else:
        products = list(db.scalars(q.order_by(order_expr, Product.id.asc()).offset(offset).limit(page_size)))
    provider_stock = provider_stock_by_product(
        db,
        products,
        source_stock_overrides=live_provider_stock,
    )

    product_ids = [p.id for p in products]
    master_counts: dict[int, int] = {}
    child_parent_map: dict[int, tuple[int, str | None]] = {}
    if product_ids:
        for mid, cnt in db.execute(
            select(ProductRoutingRule.master_product_id, func.count(ProductRoutingRule.id))
            .where(ProductRoutingRule.master_product_id.in_(product_ids))
            .group_by(ProductRoutingRule.master_product_id)
        ).all():
            master_counts[mid] = cnt
        for r in db.scalars(
            select(ProductRoutingRule)
            .options(joinedload(ProductRoutingRule.master_product))
            .where(ProductRoutingRule.child_product_id.in_(product_ids))
        ).all():
            child_parent_map[r.child_product_id] = (r.master_product_id, r.master_product.name if r.master_product else None)

    items = []
    for p in products:
        item = AdminProductListItem.model_validate(p)
        item.provider_stock = provider_stock.get(p.id)
        if p.purchase_mode == "SUPPORT_ASSISTED":
            item.support_purchase_status = (
                "AVAILABLE"
                if p.support_purchase_status == "AVAILABLE"
                and support_provider_availability.get(p.id, bool(p.availability))
                else "SOLD_OUT"
            )
        if p.fulfillment_source == "OWN_STOCK":
            item.stock_override = None
        item.is_master = bool(p.is_master)
        item.routing_sources_count = master_counts.get(p.id, 0)
        if p.id in child_parent_map:
            item.master_product_id, item.master_product_name = child_parent_map[p.id]
        item.pending_approvals_count = pending_counts_by_pid.get(p.id, 0)
        item.pending_change_types = pending_types_by_pid.get(p.id, [])
        cap = active_capacities.get(p.id)
        if cap:
            is_in_stock = cap.supplier_available and (cap.supplier_stock is None or cap.supplier_stock > 0)
            item.availability = is_in_stock
            item.stock = cap.supplier_stock
            item.balance_capacity = cap.balance_capacity
            item.purchasable_quantity = cap.available_quantity
            item.is_purchasable = cap.is_purchasable
        else:
            item.stock = _extract_stock(p)
        if p.purchase_mode == "SUPPORT_ASSISTED":
            # Support availability is a yes/no state, not an inventory count.
            # Keep purchasable_quantity as the request limit, but never report it as stock.
            item.stock = None
            item.provider_stock = None
        if (
            p.stock_override is not None
            and p.fulfillment_source != "OWN_STOCK"
            and p.purchase_mode != "SUPPORT_ASSISTED"
        ):
            override_val = max(0, p.stock_override)
            item.stock = override_val
            item.purchasable_quantity = override_val
            item.availability = override_val > 0
            item.is_purchasable = override_val > 0
        if p.fulfillment_source == "OWN_STOCK" or p.purchase_mode == "SUPPORT_ASSISTED":
            item.balance_capacity = None
        items.append(item)

    return AdminProductListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
        available_count=available_count,
        out_of_stock_count=out_of_stock_count,
        balance_purchasable_count=balance_purchasable_count,
        featured_count=featured_count,
        pending_approvals_count=pending_approvals_total,
        provider_balances=provider_balances,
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

    # Fetch pending catalog changes for this product
    from .catalog_approvals import _enrich_change_response
    from sqlalchemy import and_
    stmt_ch = select(CatalogChange).where(
        CatalogChange.status == "PENDING",
        or_(
            CatalogChange.product_id == product_id,
            and_(
                CatalogChange.provider_id == product.provider_id,
                CatalogChange.supplier_product_id == str(product.supplier_product_id),
            ),
        ),
    ).order_by(CatalogChange.created_at.desc())
    pending_changes = list(db.scalars(stmt_ch))
    enriched_changes = [_enrich_change_response(ch) for ch in pending_changes]

    resp = AdminProductDetailResponse.model_validate(product)
    provider_stock = provider_stock_by_product(db, [product]).get(product.id)
    if product.fulfillment_source == "OWN_STOCK":
        from ..services.own_stock import available_stock_count
        own_quantity = available_stock_count(db, product.id)
        support_quantity = 0
        cap = None
    elif product.purchase_mode == "SUPPORT_ASSISTED":
        own_quantity = 0
        support_quantity = 10 if support_purchase_is_available(db, product) else 0
        cap = None
        provider_stock = None
    else:
        own_quantity = 0
        support_quantity = 0
        cap = SupplierCapacityService(db, settings).get_product_capacity(product, allow_hidden=True)
        if (
            cap is not None
            and not product.is_master
            and "fail-closed" not in (cap.reason or "").lower()
        ):
            provider_stock = cap.supplier_stock
    master_cnt = 0
    m_id: int | None = None
    m_name: str | None = None
    if product.is_master:
        master_cnt = db.scalar(
            select(func.count(ProductRoutingRule.id)).where(ProductRoutingRule.master_product_id == product.id)
        ) or 0
    child_rule = db.scalar(
        select(ProductRoutingRule)
        .options(joinedload(ProductRoutingRule.master_product))
        .where(ProductRoutingRule.child_product_id == product.id)
    )
    if child_rule:
        m_id = child_rule.master_product_id
        m_name = child_rule.master_product.name if child_rule.master_product else None

    extra_fields = {
        "provider_stock": provider_stock,
        "pricing_breakdown": breakdown,
        "pending_approvals_count": len(pending_changes),
        "pending_changes": enriched_changes,
        "is_master": bool(product.is_master),
        "routing_sources_count": master_cnt,
        "master_product_id": m_id,
        "master_product_name": m_name,
    }
    if product.fulfillment_source == "OWN_STOCK":
        extra_fields.update({
            "availability": own_quantity > 0,
            "stock": own_quantity,
            "balance_capacity": None,
            "purchasable_quantity": own_quantity,
            "is_purchasable": own_quantity > 0,
            "stock_override": None,
        })
    elif product.purchase_mode == "SUPPORT_ASSISTED":
        extra_fields.update({
            "availability": support_quantity > 0,
            "support_purchase_status": "AVAILABLE" if support_quantity > 0 else "SOLD_OUT",
            "stock": None,
            "provider_stock": None,
            "balance_capacity": None,
            "purchasable_quantity": support_quantity,
            "is_purchasable": support_quantity > 0,
            "stock_override": None,
        })
    elif cap:
        is_in_stock = cap.supplier_available and (cap.supplier_stock is None or cap.supplier_stock > 0)
        extra_fields.update({
            "availability": is_in_stock,
            "stock": cap.supplier_stock,
            "balance_capacity": cap.balance_capacity,
            "purchasable_quantity": cap.available_quantity,
            "is_purchasable": cap.is_purchasable,
        })
    if (
        product.stock_override is not None
        and product.fulfillment_source != "OWN_STOCK"
        and product.purchase_mode != "SUPPORT_ASSISTED"
    ):
        override_val = max(0, product.stock_override)
        extra_fields.update({
            "availability": override_val > 0,
            "stock": override_val,
            "purchasable_quantity": override_val,
            "is_purchasable": override_val > 0,
        })
    return resp.model_copy(update=extra_fields)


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
    if body.purchase_mode == "SUPPORT_ASSISTED" and body.fulfillment_source == "OWN_STOCK":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Own stock can only be used with direct checkout products.",
        )
    if body.purchase_mode == "DIRECT" and body.supplier_cost <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Direct checkout products require a supplier cost greater than zero.",
        )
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
        purchase_mode=body.purchase_mode,
        support_purchase_status=body.support_purchase_status,
        fulfillment_source=body.fulfillment_source,
        own_stock_delivery_template=(body.own_stock_delivery_template or "").strip() or None,
        product_metadata={
            **({"broadcast_image_url": body.broadcast_image_url.strip()} if body.broadcast_image_url and body.broadcast_image_url.strip() else {}),
            **({"is_featured": True} if body.is_featured else {}),
            **({"stock_override": body.stock_override} if body.stock_override is not None and body.stock_override >= 0 else {}),
            **({"original_price": str(body.original_price)} if body.original_price is not None and body.original_price > 0 else {}),
        },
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
            "original_price": str(product.original_price) if product.original_price else None,
            "supplier_cost": str(product.supplier_cost),
        },
        ip_address=_get_client_ip(request),
    )

    # Automatic broadcast draft creation for new products
    if product.is_active and product.store_visible:
        try:
            from ..services.broadcast_draft_service import BroadcastDraftService
            bds = BroadcastDraftService(db, settings=get_settings())
            bds.on_product_created(product)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Failed to create auto broadcast draft for product %s: %s", product.id, exc)

    return AdminProductDetailResponse.model_validate(product)


@router.post(
    "/merge",
    response_model=AdminProductRoutingDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a merged master product with waterfall routing",
)
def create_product_merge(
    body: AdminProductMergeRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductRoutingDetailResponse:
    """Create a new Master Product and establish priority routing across children."""
    svc = ProductGroupAdminService(db, settings)
    return svc.create_merge(
        body=body,
        admin_user_id=admin.id if admin.id else None,
        ip_address=_get_client_ip(request),
    )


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

    next_purchase_mode = body.purchase_mode or product.purchase_mode
    next_fulfillment_source = body.fulfillment_source or product.fulfillment_source
    if next_fulfillment_source == "OWN_STOCK" and product.is_master:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Master products use routed supplier fulfillment and cannot use own stock.",
        )
    if next_purchase_mode == "SUPPORT_ASSISTED" and next_fulfillment_source == "OWN_STOCK":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Own stock can only be used with direct checkout products.",
        )

    catalog_svc = CatalogService(db, settings=settings)
    changes: dict = {}

    try:
        from ..services.broadcast_draft_service import BroadcastDraftService
        _pre_bds = BroadcastDraftService(db, settings=settings)
        was_effective_available = (
            product.is_active
            and product.store_visible
            and product.availability
            and _pre_bds._get_product_available_quantity(product) > 0
        )
    except Exception:
        was_effective_available = False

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

    # Purchase path
    if body.purchase_mode is not None and body.purchase_mode != product.purchase_mode:
        old_mode = product.purchase_mode
        product.purchase_mode = body.purchase_mode
        changes["purchase_mode"] = {"from": old_mode, "to": body.purchase_mode}

    if (
        body.support_purchase_status is not None
        and body.support_purchase_status != product.support_purchase_status
    ):
        old_status = product.support_purchase_status
        product.support_purchase_status = body.support_purchase_status
        changes["support_purchase_status"] = {"from": old_status, "to": body.support_purchase_status}

    if body.fulfillment_source is not None and body.fulfillment_source != product.fulfillment_source:
        old_source = product.fulfillment_source
        product.fulfillment_source = body.fulfillment_source
        changes["fulfillment_source"] = {"from": old_source, "to": body.fulfillment_source}

    if (
        body.own_stock_delivery_template is not None
        and body.own_stock_delivery_template != product.own_stock_delivery_template
    ):
        old_template = product.own_stock_delivery_template
        product.own_stock_delivery_template = body.own_stock_delivery_template.strip() or None
        changes["own_stock_delivery_template_changed"] = old_template != product.own_stock_delivery_template

    # Display order
    if body.display_order is not None and body.display_order != product.display_order:
        old_order = product.display_order
        product.display_order = body.display_order
        changes["display_order"] = {"from": old_order, "to": body.display_order}

    # Broadcast Image URL
    if body.broadcast_image_url is not None:
        meta = dict(product.product_metadata or {})
        clean_url = body.broadcast_image_url.strip() if body.broadcast_image_url.strip() else None
        old_url = meta.get("broadcast_image_url")
        if clean_url != old_url:
            if clean_url:
                meta["broadcast_image_url"] = clean_url
            else:
                meta.pop("broadcast_image_url", None)
            product.product_metadata = meta
            changes["broadcast_image_url"] = {"from": old_url, "to": clean_url}

    # Today's Pick / Featured Slider toggle
    if body.is_featured is not None:
        meta = dict(product.product_metadata or {})
        old_featured = bool(meta.get("is_featured") or meta.get("todays_pick"))
        if body.is_featured != old_featured:
            if body.is_featured:
                meta["is_featured"] = True
            else:
                meta.pop("is_featured", None)
                meta.pop("todays_pick", None)
            product.product_metadata = meta
            changes["is_featured"] = {"from": old_featured, "to": body.is_featured}

    # Manual Stock Override
    if body.stock_override is not None:
        meta = dict(product.product_metadata or {})
        old_stock = meta.get("stock_override")
        if body.stock_override < 0:
            meta.pop("stock_override", None)
            new_stock = None
        else:
            meta["stock_override"] = body.stock_override
            new_stock = body.stock_override
        if old_stock != new_stock:
            product.product_metadata = meta
            changes["stock_override"] = {"from": old_stock, "to": new_stock}

    # Manual Original / Previous Price
    if body.clear_original_price or (body.original_price is not None and body.original_price <= 0):
        meta = dict(product.product_metadata or {})
        old_val = meta.pop("original_price", None)
        if old_val is not None:
            product.product_metadata = meta
            changes["original_price"] = {"from": old_val, "to": None}
    elif body.original_price is not None and body.original_price > 0:
        meta = dict(product.product_metadata or {})
        old_val = meta.get("original_price")
        new_val = str(body.original_price)
        if str(old_val) != new_val:
            meta["original_price"] = new_val
            product.product_metadata = meta
            changes["original_price"] = {"from": old_val, "to": new_val}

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

        try:
            from ..services.broadcast_draft_service import BroadcastDraftService
            bds = BroadcastDraftService(db, settings=get_settings())
            # If product became hidden or inactive, supersede any pending drafts
            if not product.is_active or not product.store_visible:
                bds.on_product_archived_or_hidden(product_id)
            else:
                is_effective_available = (
                    product.is_active
                    and product.store_visible
                    and product.availability
                    and bds._get_product_available_quantity(product) > 0
                )
                if not was_effective_available and is_effective_available:
                    bds.on_stock_replenished(product)
                else:
                    # If name changed or general updates, refresh existing pending drafts
                    pending = db.scalars(
                        select(BroadcastDraft).where(
                            BroadcastDraft.product_id == product_id,
                            BroadcastDraft.status == "PENDING_APPROVAL",
                        )
                    ).all()
                    for d in pending:
                        bds.refresh_draft(d.id)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Broadcast hook error in update_product: %s", exc)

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

    try:
        from ..services.broadcast_draft_service import BroadcastDraftService
        bds = BroadcastDraftService(db, settings=get_settings())
        bds.on_product_archived_or_hidden(product_id)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Broadcast hook error in archive_product: %s", exc)


# ---------------------------------------------------------------------------
# Product Grouping / Waterfall Routing Endpoints (Phase 3 & Phase 8)
# ---------------------------------------------------------------------------


@router.get(
    "/grouping/diagnostics",
    response_model=AdminGroupingDiagnosticsOverviewResponse,
    summary="Get operational diagnostics overview for all master product groups",
)
def get_grouping_diagnostics(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminGroupingDiagnosticsOverviewResponse:
    """Read-only operational health, profitability, capacity parity, and fulfillment review queue."""
    svc = ProductGroupMonitoringService(db, settings)
    return svc.get_full_diagnostics_overview()


@router.get(
    "/{product_id}/routing/diagnostics",
    response_model=AdminGroupingDiagnosticsOverviewResponse,
    summary="Get operational diagnostics for a single master product",
)
def get_single_product_routing_diagnostics(
    product_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminGroupingDiagnosticsOverviewResponse:
    """Read-only operational health and route diagnostic breakdown for a specific Master Product."""
    svc = ProductGroupMonitoringService(db, settings)
    return svc.get_full_diagnostics_overview(master_id=product_id)


@router.get(
    "/{product_id}/routing",
    response_model=AdminProductRoutingDetailResponse,
    summary="Get master product routing configuration",
)
def get_product_routing(
    product_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductRoutingDetailResponse:
    """Inspect the routing configuration and live metrics of a Master Product."""
    svc = ProductGroupAdminService(db, settings)
    return svc.get_routing_detail(product_id)


@router.put(
    "/{product_id}/routing",
    response_model=AdminProductRoutingDetailResponse,
    summary="Update master product routing configuration",
)
def update_product_routing(
    product_id: int,
    body: AdminProductRoutingUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductRoutingDetailResponse:
    """Atomically update master presentation fields, reorder, add, or remove child routes."""
    svc = ProductGroupAdminService(db, settings)
    return svc.update_routing(
        master_product_id=product_id,
        body=body,
        admin_user_id=admin.id if admin.id else None,
        ip_address=_get_client_ip(request),
    )


@router.post(
    "/{product_id}/unmerge",
    response_model=AdminProductUnmergeResponse,
    summary="Unmerge a master product group",
)
def unmerge_product(
    product_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminProductUnmergeResponse:
    """Dissolve a Master Product group, restoring child products to standalone storefront."""
    svc = ProductGroupAdminService(db, settings)
    return svc.unmerge(
        master_product_id=product_id,
        admin_user_id=admin.id if admin.id else None,
        ip_address=_get_client_ip(request),
    )



