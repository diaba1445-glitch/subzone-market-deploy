"""Phase 3: Product Grouping & Waterfall Routing Administration Service.

Handles merge creation, routing inspection, atomic route updates, and safe unmerge
operations for Master Products and their routed children.
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Product, ProductRoutingRule, Provider
from ..pricing import calculate_profit, money
from ..schemas import (
    AdminChildRoutingItemResponse,
    AdminProductMergeChildItem,
    AdminProductMergeRequest,
    AdminProductRoutingDetailResponse,
    AdminProductRoutingUpdateRequest,
    AdminProductUnmergeResponse,
)
from ..services.admin_audit import log_admin_audit
from ..services.effective_capacity import EffectiveCapacityService
from ..services.pricing_settings_service import PricingSettingsService
from ..services.product_routing import ProductRoutingService

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Metadata Extraction Helpers
# ---------------------------------------------------------------------------


def extract_delivery_type(product: Product) -> str:
    """Normalize delivery mechanism (team_invite vs cdk)."""
    meta = product.product_metadata or {}
    raw = meta.get("supplier_raw") or {}
    reseller_type = str(raw.get("reseller_product_type") or "").strip().lower()
    delivery_type = str(product.delivery_type or "").strip().lower()
    if reseller_type == "team_invite" or delivery_type == "team_invite":
        return "team_invite"
    return "cdk"


def extract_duration(product: Product) -> str | None:
    """Extract and normalize duration string if present."""
    d = (product.duration or "").strip()
    if d:
        return d.lower()
    meta = product.product_metadata or {}
    raw = meta.get("supplier_raw") or {}
    meta_d = str(meta.get("duration") or raw.get("duration") or "").strip()
    return meta_d.lower() if meta_d else None


def extract_region(product: Product) -> str | None:
    """Extract and normalize region / country lock string if present."""
    meta = product.product_metadata or {}
    raw = meta.get("supplier_raw") or {}
    reg = str(
        meta.get("region")
        or meta.get("country")
        or meta.get("region_lock")
        or raw.get("region")
        or ""
    ).strip()
    return reg.lower() if reg else None


# ---------------------------------------------------------------------------
# ProductGroupAdminService
# ---------------------------------------------------------------------------


class ProductGroupAdminService:
    """Encapsulates admin business logic, validation, and lifecycle for Product Grouping."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # -----------------------------------------------------------------------
    # Profitability Calculation
    # -----------------------------------------------------------------------

    def calculate_margin(
        self, customer_price: Decimal, child_cost: Decimal, quantity: int = 1
    ) -> tuple[Decimal, Decimal, bool]:
        """Return (expected_profit, min_profit, is_profitable) for a candidate child."""
        effective = PricingSettingsService(self.db).get_effective(self.settings)
        amount = money(customer_price * quantity)
        cost = money(child_cost * quantity)
        payment_fee = money(amount * effective.gateway_fee_percent / Decimal("100"))
        risk_reserve = money(effective.risk_reserve * quantity)
        profit = calculate_profit(amount, cost, payment_fee, risk_reserve)
        min_profit = money(effective.min_profit)
        return profit, min_profit, (profit >= min_profit)

    # -----------------------------------------------------------------------
    # Multi-Child Validation
    # -----------------------------------------------------------------------

    def validate_children_configuration(
        self,
        child_items: list[AdminProductMergeChildItem],
        customer_price: Decimal,
        master_id: int | None = None,
    ) -> list[tuple[Product, int, bool]]:
        """Validate all proposed child products against grouping invariants.

        Returns list of (child_product, normalized_priority, is_enabled).
        Raises HTTPException(400) on any validation failure.
        """
        if not child_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="At least one child product must be provided.",
            )

        # 1. Duplicate check within submitted request
        seen_ids: set[int] = set()
        duplicate_ids: list[int] = []
        for item in child_items:
            if item.child_product_id in seen_ids:
                duplicate_ids.append(item.child_product_id)
            seen_ids.add(item.child_product_id)

        if duplicate_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate child product ID(s) submitted: {duplicate_ids}",
            )

        # 2. Existence check
        child_ids = [item.child_product_id for item in child_items]
        products_by_id = {
            p.id: p
            for p in self.db.scalars(
                select(Product).where(Product.id.in_(child_ids))
            ).all()
        }

        missing_ids = [cid for cid in child_ids if cid not in products_by_id]
        if missing_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Child product(s) not found: {missing_ids}",
            )

        # 3. Individual candidate invariants
        common_delivery_type: str | None = None
        common_duration: str | None = None
        common_region: str | None = None

        validated_list: list[tuple[Product, int, bool]] = []
        unprofitable_enabled: list[dict[str, Any]] = []
        has_any_profitable_enabled = False

        for idx, item in enumerate(child_items):
            child = products_by_id[item.child_product_id]

            # Invariant: Self-reference prevented
            if master_id is not None and child.id == master_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Master Product cannot be its own child (ID: {child.id}).",
                )

            # Invariant: No nested Master Products
            if child.is_master:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Child product '{child.name}' (ID: {child.id}) is a Master Product. Nested master groups are not permitted.",
                )

            # Routed fulfillment invokes supplier providers directly; own-stock
            # items must remain standalone so they cannot be sold without their
            # inventory reservation path.
            if child.fulfillment_source == "OWN_STOCK":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Own-stock product '{child.name}' (ID: {child.id}) cannot be used as a routed child.",
                )

            # Invariant: Active state & availability
            if not child.is_active or not child.availability:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Child product '{child.name}' (ID: {child.id}) is inactive or unavailable and cannot be grouped.",
                )

            # Invariant: Provider active
            if child.provider and not child.provider.is_active:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Provider for child product '{child.name}' (ID: {child.id}) is inactive.",
                )

            # Invariant: Single Master per Child (not already assigned to another master)
            existing_rule = self.db.scalar(
                select(ProductRoutingRule).where(
                    ProductRoutingRule.child_product_id == child.id
                )
            )
            if existing_rule and existing_rule.master_product_id != master_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Child product '{child.name}' (ID: {child.id}) is already assigned to Master Product ID {existing_rule.master_product_id}.",
                )

            # Delivery compatibility check
            c_delivery = extract_delivery_type(child)
            if common_delivery_type is None:
                common_delivery_type = c_delivery
            elif c_delivery != common_delivery_type:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Delivery type mismatch: Cannot group '{child.name}' ({c_delivery}) "
                        f"with products of type ({common_delivery_type}). All children must share the same delivery type."
                    ),
                )

            # Duration compatibility check
            c_dur = extract_duration(child)
            if c_dur:
                if common_duration is None:
                    common_duration = c_dur
                elif c_dur != common_duration:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Duration mismatch: Child '{child.name}' has duration '{c_dur}' "
                            f"which conflicts with '{common_duration}'. All children must share compatible duration."
                        ),
                    )

            # Region compatibility check
            c_reg = extract_region(child)
            if c_reg:
                if common_region is None:
                    common_region = c_reg
                elif c_reg != common_region:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Region mismatch: Child '{child.name}' has region '{c_reg}' "
                            f"which conflicts with '{common_region}'. All children must share compatible region."
                        ),
                    )

            # Profitability check against Master Price
            profit, min_profit, is_prof = self.calculate_margin(
                customer_price, child.supplier_cost
            )
            if item.is_enabled:
                if is_prof:
                    has_any_profitable_enabled = True
                else:
                    unprofitable_enabled.append(
                        {
                            "child_product_id": child.id,
                            "name": child.name,
                            "supplier_cost": str(child.supplier_cost),
                            "required_min_profit": str(min_profit),
                            "expected_profit": str(profit),
                        }
                    )

            # Deterministic priority normalization:
            # Use explicit priority if provided, else order index + 1
            explicit_p = item.priority if item.priority is not None else (idx + 1)
            validated_list.append((child, explicit_p, item.is_enabled))

        # Profitability validation: at least ONE enabled child must be profitable
        has_any_enabled = any(item.is_enabled for item in child_items)
        if has_any_enabled and not has_any_profitable_enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "unprofitable_child",
                    "message": "The proposed master price makes all enabled fallback children unprofitable.",
                    "unprofitable_children": unprofitable_enabled,
                },
            )

        # Invariant 4: Normalize priorities strictly to contiguous 1..N based on requested order
        # Sort primarily by requested explicit_p, stable secondary by original index
        sorted_candidates = sorted(validated_list, key=lambda x: x[1])
        normalized_result: list[tuple[Product, int, bool]] = []
        for norm_p, (child, _, is_en) in enumerate(sorted_candidates, start=1):
            normalized_result.append((child, norm_p, is_en))

        return normalized_result

    # -----------------------------------------------------------------------
    # Merge Creation (POST /merge)
    # -----------------------------------------------------------------------

    def create_merge(
        self,
        body: AdminProductMergeRequest,
        admin_user_id: int | None = None,
        ip_address: str | None = None,
    ) -> AdminProductRoutingDetailResponse:
        """Create a Master Product and atomic routing rules across the submitted children."""
        # 1. Parse children from request
        child_items: list[AdminProductMergeChildItem] = []
        if body.children:
            child_items = body.children
        elif body.child_product_ids:
            child_items = [
                AdminProductMergeChildItem(
                    child_product_id=cid, priority=idx + 1, is_enabled=True
                )
                for idx, cid in enumerate(body.child_product_ids)
            ]
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either 'children' or 'child_product_ids' must be provided.",
            )

        # 2. Strict validation across all submitted children
        validated_children = self.validate_children_configuration(
            child_items=child_items,
            customer_price=body.customer_price,
            master_id=None,
        )

        p1_child = validated_children[0][0]
        delivery_type = extract_delivery_type(p1_child)
        common_duration = extract_duration(p1_child)

        # 3. Create Master Product (NO synthetic provider — uses real p1 provider_id for FK safety)
        master_slug = f"master_{uuid.uuid4().hex[:12]}"
        meta: dict[str, Any] = {
            "is_master_group": True,
            "routing_strategy": "team_invite_batch"
            if delivery_type == "team_invite"
            else "cdk_split",
        }
        if body.broadcast_image_url:
            meta["broadcast_image_url"] = body.broadcast_image_url.strip()

        master = Product(
            provider_id=p1_child.provider_id,
            supplier_product_id=master_slug,
            name=body.name.strip(),
            customer_price=money(body.customer_price),
            supplier_cost=money(p1_child.supplier_cost),
            currency=p1_child.currency or "EGP",
            category_id=body.category_id or p1_child.category_id,
            description=body.description,
            duration=common_duration,
            delivery_type=delivery_type,
            product_metadata=meta,
            is_master=True,
            store_visible=True,
            is_active=True,
            availability=True,
        )
        self.db.add(master)
        self.db.flush()

        # 4. Hide children from standalone storefront & create routing rules
        created_rules: list[ProductRoutingRule] = []
        for child, priority, is_enabled in validated_children:
            child.store_visible = False
            rule = ProductRoutingRule(
                master_product_id=master.id,
                child_product_id=child.id,
                priority=priority,
                is_enabled=is_enabled,
            )
            self.db.add(rule)
            created_rules.append(rule)

        # 5. Audit Logging (Caller-managed atomic transaction)
        audit_details = {
            "master_product_id": master.id,
            "master_name": master.name,
            "customer_price": str(master.customer_price),
            "children_count": len(validated_children),
            "children": [
                {
                    "child_product_id": c.id,
                    "name": c.name,
                    "priority": p,
                    "is_enabled": en,
                }
                for c, p, en in validated_children
            ],
        }
        log_admin_audit(
            db=self.db,
            action="PRODUCT_MERGE_CREATED",
            admin_user_id=admin_user_id,
            resource_type="product",
            resource_id=str(master.id),
            details=audit_details,
            ip_address=ip_address,
            commit=False,
        )

        self.db.commit()
        self.db.refresh(master)

        return self.get_routing_detail(master.id)

    # -----------------------------------------------------------------------
    # Get Routing Detail (GET /{id}/routing)
    # -----------------------------------------------------------------------

    def get_routing_detail(self, master_product_id: int) -> AdminProductRoutingDetailResponse:
        """Inspect the routing configuration and live metrics of a Master Product."""
        master = self.db.get(Product, master_product_id)
        if master is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
            )

        if not master.is_master:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product '{master.name}' (ID: {master.id}) is not a Master Product.",
            )

        rules = list(
            self.db.scalars(
                select(ProductRoutingRule)
                .where(ProductRoutingRule.master_product_id == master.id)
                .order_by(ProductRoutingRule.priority.asc(), ProductRoutingRule.id.asc())
            ).all()
        )

        effective_svc = EffectiveCapacityService(self.db, self.settings)
        routing_svc = ProductRoutingService(self.db, self.settings)
        master_cap = routing_svc.get_master_capacity(master)

        from .product_group_monitoring import ProductGroupMonitoringService

        monitoring_svc = ProductGroupMonitoringService(self.db, self.settings)

        child_responses: list[AdminChildRoutingItemResponse] = []
        for rule in rules:
            child = rule.child_product
            if child is None:
                continue

            cap = effective_svc.get_effective_capacity(child, live=False, allow_hidden=True)
            profit_breakdown = monitoring_svc.calculate_route_profitability(
                master, child, quantity=1
            )
            route_status, status_reason = monitoring_svc.classify_route_status(
                master, child, rule, profit_breakdown.is_profitable
            )

            prov_name = child.provider.name if child.provider else "Unknown"
            prov_slug = child.provider.slug if child.provider else "unknown"

            child_responses.append(
                AdminChildRoutingItemResponse(
                    child_product_id=child.id,
                    name=child.name,
                    custom_name=child.custom_name,
                    provider_id=child.provider_id,
                    provider_name=prov_name,
                    provider_slug=prov_slug,
                    priority=rule.priority,
                    is_enabled=rule.is_enabled,
                    is_active=child.is_active,
                    availability=child.availability,
                    effective_capacity=cap.effective_quantity,
                    supplier_cost=child.supplier_cost,
                    calculated_profit=profit_breakdown.projected_profit,
                    is_profitable=profit_breakdown.is_profitable,
                    payment_fee=profit_breakdown.payment_fee,
                    risk_reserve=profit_breakdown.risk_reserve,
                    minimum_required_profit=profit_breakdown.minimum_required_profit,
                    route_status=route_status,
                    status_reason=status_reason,
                    delivery_type=extract_delivery_type(child),
                    duration=extract_duration(child),
                    region=extract_region(child),
                    compatibility={
                        "delivery_type": extract_delivery_type(child),
                        "duration": extract_duration(child),
                        "region": extract_region(child),
                    },
                )
            )

        meta = master.product_metadata or {}
        health_summaries = monitoring_svc.get_master_health_summary(master_id=master.id)
        health_summary = health_summaries[0] if health_summaries else None
        capacity_items = monitoring_svc.detect_capacity_health(master_id=master.id)
        has_capacity_mismatch = capacity_items[0].has_mismatch if capacity_items else False

        return AdminProductRoutingDetailResponse(
            master_product_id=master.id,
            name=master.name,
            customer_price=master.customer_price,
            currency=master.currency or "EGP",
            is_master=master.is_master,
            store_visible=master.store_visible,
            is_active=master.is_active,
            availability=master.availability,
            category_id=master.category_id,
            broadcast_image_url=meta.get("broadcast_image_url"),
            aggregate_capacity=master_cap.effective_quantity,
            delivery_type=master.delivery_type,
            children=child_responses,
            health_summary=health_summary,
            capacity_mismatch=has_capacity_mismatch,
        )

    # -----------------------------------------------------------------------
    # Update Routing (PUT /{id}/routing)
    # -----------------------------------------------------------------------

    def update_routing(
        self,
        master_product_id: int,
        body: AdminProductRoutingUpdateRequest,
        admin_user_id: int | None = None,
        ip_address: str | None = None,
    ) -> AdminProductRoutingDetailResponse:
        """Atomically update master presentation fields, reorder, add, or remove child routes."""
        master = self.db.scalar(
            select(Product)
            .where(Product.id == master_product_id)
            .with_for_update()
        )
        if master is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Master Product not found"
            )

        if not master.is_master:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product '{master.name}' (ID: {master.id}) is not a Master Product.",
            )

        # 1. Determine effective price to validate against
        effective_price = (
            body.customer_price if body.customer_price is not None else master.customer_price
        )

        child_items = [
            AdminProductMergeChildItem(
                child_product_id=r.child_product_id,
                priority=r.priority,
                is_enabled=r.is_enabled,
            )
            for r in body.rules
        ]

        # 2. Validate all submitted children
        validated_children = self.validate_children_configuration(
            child_items=child_items,
            customer_price=effective_price,
            master_id=master.id,
        )

        # 3. Load existing rules
        existing_rules = {
            r.child_product_id: r
            for r in self.db.scalars(
                select(ProductRoutingRule).where(
                    ProductRoutingRule.master_product_id == master.id
                )
            ).all()
        }

        submitted_child_ids = {c.id for c, _, _ in validated_children}

        # 4. Handle removed children (existing in DB but omitted from submitted list)
        removed_child_ids: list[int] = []
        for child_id, old_rule in existing_rules.items():
            if child_id not in submitted_child_ids:
                self.db.delete(old_rule)
                removed_child_ids.append(child_id)
                # Restore child visibility for removed children
                child_prod = self.db.get(Product, child_id)
                if child_prod:
                    child_prod.store_visible = True

        # 5. Apply new/updated routing rules & ensure grouped children remain hidden
        for child, norm_priority, is_enabled in validated_children:
            child.store_visible = False
            rule = existing_rules.get(child.id)
            if rule is None:
                rule = ProductRoutingRule(
                    master_product_id=master.id,
                    child_product_id=child.id,
                    priority=norm_priority,
                    is_enabled=is_enabled,
                )
                self.db.add(rule)
            else:
                rule.priority = norm_priority
                rule.is_enabled = is_enabled

        # 6. Update master presentation fields if provided
        changes: dict[str, Any] = {}
        if body.name is not None and body.name.strip() != master.name:
            changes["name"] = {"from": master.name, "to": body.name.strip()}
            master.name = body.name.strip()

        if body.customer_price is not None and body.customer_price != master.customer_price:
            changes["customer_price"] = {
                "from": str(master.customer_price),
                "to": str(body.customer_price),
            }
            master.customer_price = money(body.customer_price)

        if body.description is not None and body.description != master.description:
            changes["description"] = "updated"
            master.description = body.description

        if body.category_id is not None and body.category_id != master.category_id:
            changes["category_id"] = {"from": master.category_id, "to": body.category_id}
            master.category_id = body.category_id

        if body.broadcast_image_url is not None:
            meta = dict(master.product_metadata or {})
            clean_url = body.broadcast_image_url.strip() if body.broadcast_image_url.strip() else None
            meta["broadcast_image_url"] = clean_url
            master.product_metadata = meta
            changes["broadcast_image_url"] = clean_url

        # 7. Audit Logging
        audit_details = {
            "master_product_id": master.id,
            "presentation_changes": changes,
            "removed_child_ids": removed_child_ids,
            "updated_children": [
                {
                    "child_product_id": c.id,
                    "priority": p,
                    "is_enabled": en,
                }
                for c, p, en in validated_children
            ],
        }
        log_admin_audit(
            db=self.db,
            action="PRODUCT_ROUTING_UPDATED",
            admin_user_id=admin_user_id,
            resource_type="product",
            resource_id=str(master.id),
            details=audit_details,
            ip_address=ip_address,
            commit=False,
        )

        self.db.commit()
        self.db.refresh(master)

        return self.get_routing_detail(master.id)

    # -----------------------------------------------------------------------
    # Unmerge (POST /{id}/unmerge)
    # -----------------------------------------------------------------------

    def unmerge(
        self,
        master_product_id: int,
        admin_user_id: int | None = None,
        ip_address: str | None = None,
    ) -> AdminProductUnmergeResponse:
        """Dissolve a Master Product group, restoring child products to standalone storefront."""
        master = self.db.scalar(
            select(Product)
            .where(Product.id == master_product_id)
            .with_for_update()
        )
        if master is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
            )

        if not master.is_master:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product '{master.name}' (ID: {master.id}) is not a Master Product.",
            )

        rules = list(
            self.db.scalars(
                select(ProductRoutingRule).where(
                    ProductRoutingRule.master_product_id == master.id
                )
            ).all()
        )

        restored_child_ids: list[int] = []
        for rule in rules:
            child = rule.child_product
            if child is not None:
                child.store_visible = True
                restored_child_ids.append(child.id)
            self.db.delete(rule)

        # Master Product Lifecycle:
        # We do NOT hard delete the Master row to preserve foreign key integrity
        # for past orders, financial snapshots, and allocations.
        # Instead, we archive it.
        master.is_active = False
        master.store_visible = False
        master.availability = False
        master.is_master = False  # De-flagged from master catalog

        meta = dict(master.product_metadata or {})
        meta["unmerged_at"] = datetime.now(UTC).isoformat()
        master.product_metadata = meta

        # Audit Logging
        log_admin_audit(
            db=self.db,
            action="PRODUCT_UNMERGED",
            admin_user_id=admin_user_id,
            resource_type="product",
            resource_id=str(master.id),
            details={
                "master_product_id": master.id,
                "master_name": master.name,
                "restored_children_count": len(restored_child_ids),
                "restored_child_ids": restored_child_ids,
            },
            ip_address=ip_address,
            commit=False,
        )

        self.db.commit()

        return AdminProductUnmergeResponse(
            master_product_id=master.id,
            status="UNMERGED",
            restored_children_count=len(restored_child_ids),
            restored_child_ids=restored_child_ids,
            message=f"Master Product '{master.name}' unmerged successfully. {len(restored_child_ids)} child product(s) restored.",
        )
