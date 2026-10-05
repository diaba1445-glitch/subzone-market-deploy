"""Phase 8: Product Grouping Operational Observability & Diagnostic Service.

Provides authoritative read-only diagnostics for Master Product groups, routing rules,
fulfillment safety, capacity parity, and provider operational health.

CRITICAL ARCHITECTURAL DISTINCTION:
  Monitoring / Diagnostic
          ↓
  observes profitability and operational route status

  Backend Routing Engine (ProductRoutingService)
          ↓
  authoritatively decides runtime fulfillment eligibility.

This service NEVER mutates state, executes orders, alters prices, or modifies routing rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    Order,
    OrderFulfillmentAllocation,
    Product,
    ProductRoutingRule,
    Provider,
)
from ..pricing import calculate_profit, money
from ..schemas import (
    AdminCapacityHealthItemResponse,
    AdminFulfillmentReviewItemResponse,
    AdminGroupingDiagnosticsOverviewResponse,
    AdminMasterHealthSummaryResponse,
    AdminProviderHealthItemResponse,
    AdminRouteHealthDiagnosticResponse,
    AdminSuspiciousFulfillmentItemResponse,
)
from .catalog import resolve_final_price
from .pricing_settings_service import PricingSettingsService
from .product_group_admin import (
    extract_delivery_type,
    extract_duration,
    extract_region,
)


# Operational Route Status Classification Enum
ROUTE_STATUS_ELIGIBLE = "ELIGIBLE"
ROUTE_STATUS_DISABLED = "DISABLED"
ROUTE_STATUS_INACTIVE_CHILD = "INACTIVE_CHILD"
ROUTE_STATUS_UNAVAILABLE = "UNAVAILABLE"
ROUTE_STATUS_INACTIVE_PROVIDER = "INACTIVE_PROVIDER"
ROUTE_STATUS_UNPROFITABLE = "UNPROFITABLE"
ROUTE_STATUS_INCOMPATIBLE = "INCOMPATIBLE"


@dataclass(frozen=True)
class RouteProfitabilityBreakdown:
    """Authoritative production profitability breakdown for a child fulfillment route."""
    master_product_id: int
    master_name: str
    child_product_id: int
    child_name: str
    provider: str
    customer_price: Decimal
    supplier_cost: Decimal
    payment_fee: Decimal
    risk_reserve: Decimal
    minimum_required_profit: Decimal
    projected_profit: Decimal
    is_profitable: bool


class ProductGroupMonitoringService:
    """Read-only operational monitoring and diagnostic service for product grouping."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # -----------------------------------------------------------------------
    # 1. Authoritative Profitability Calculation
    # -----------------------------------------------------------------------

    def calculate_route_profitability(
        self,
        master_product: Product,
        child_product: Product,
        quantity: int = 1,
    ) -> RouteProfitabilityBreakdown:
        """Compute the authoritative production profitability breakdown for a route.

        Formula:
            projected_profit = customer_price - supplier_cost - payment_fee - risk_reserve
            is_profitable = projected_profit >= minimum_required_profit

        Reuses PricingSettingsService and calculate_profit from production pricing engine.
        Does NOT hardcode any fee or profit threshold.
        """
        qty = max(1, quantity)
        effective = PricingSettingsService(self.db).get_effective(self.settings)

        final_price = resolve_final_price(master_product)
        amount = money(final_price * qty)
        child_cost = money(child_product.supplier_cost * qty)
        payment_fee = money(amount * effective.gateway_fee_percent / Decimal("100"))
        risk_reserve = money(effective.risk_reserve * qty)

        projected_profit = calculate_profit(amount, child_cost, payment_fee, risk_reserve)
        min_profit = money(effective.min_profit)
        is_profitable = projected_profit >= min_profit

        prov_name = child_product.provider.name if child_product.provider else "Unknown"

        return RouteProfitabilityBreakdown(
            master_product_id=master_product.id,
            master_name=master_product.name,
            child_product_id=child_product.id,
            child_name=child_product.name,
            provider=prov_name,
            customer_price=final_price,
            supplier_cost=child_product.supplier_cost,
            payment_fee=payment_fee,
            risk_reserve=risk_reserve,
            minimum_required_profit=min_profit,
            projected_profit=projected_profit,
            is_profitable=is_profitable,
        )

    # -----------------------------------------------------------------------
    # 2. Operational Route Status Classification
    # -----------------------------------------------------------------------

    def classify_route_status(
        self,
        master_product: Product,
        child_product: Product,
        rule: ProductRoutingRule,
        is_profitable: bool,
    ) -> tuple[str, str | None]:
        """Classify each child route into one clear operational state.

        States:
          ELIGIBLE: Active, available, compatible, and profitable.
          DISABLED: Explicitly disabled via rule.is_enabled = False.
          INACTIVE_CHILD: Child product is deactivated (is_active = False).
          UNAVAILABLE: Child product is marked out-of-stock / unavailable.
          INACTIVE_PROVIDER: Child's provider is inactive.
          UNPROFITABLE: Net profit fails the authoritative minimum profit requirement.
          INCOMPATIBLE: Delivery type or duration mismatch with master product.
        """
        if not rule.is_enabled:
            return ROUTE_STATUS_DISABLED, "Route is explicitly disabled by administrator."

        if not child_product.is_active:
            return ROUTE_STATUS_INACTIVE_CHILD, "Child product is deactivated (is_active=False)."

        if not child_product.availability:
            return ROUTE_STATUS_UNAVAILABLE, "Child product is marked unavailable (availability=False)."

        if child_product.provider and not child_product.provider.is_active:
            return (
                ROUTE_STATUS_INACTIVE_PROVIDER,
                f"Supplier provider '{child_product.provider.name}' is inactive.",
            )

        # Compatibility check
        master_del = (master_product.delivery_type or "cdk").lower()
        child_del = (extract_delivery_type(child_product) or "cdk").lower()
        if master_del != child_del:
            return (
                ROUTE_STATUS_INCOMPATIBLE,
                f"Delivery type mismatch: Master '{master_del}' vs Child '{child_del}'.",
            )

        master_dur = extract_duration(master_product)
        child_dur = extract_duration(child_product)
        if master_dur and child_dur and master_dur != child_dur:
            return (
                ROUTE_STATUS_INCOMPATIBLE,
                f"Duration mismatch: Master '{master_dur}' vs Child '{child_dur}'.",
            )

        if not is_profitable:
            return (
                ROUTE_STATUS_UNPROFITABLE,
                "Projected profit after payment fee and risk reserve is below minimum required profit.",
            )

        return ROUTE_STATUS_ELIGIBLE, "Route is healthy and eligible for fulfillment."

    # -----------------------------------------------------------------------
    # 3. Route Health Diagnostics (Active Groups)
    # -----------------------------------------------------------------------

    def get_route_diagnostics(
        self, master_id: int | None = None
    ) -> list[AdminRouteHealthDiagnosticResponse]:
        """Inspect health and operational status for all routing rules."""
        from .effective_capacity import EffectiveCapacityService

        effective_svc = EffectiveCapacityService(self.db, self.settings)

        query = (
            select(ProductRoutingRule)
            .join(Product, ProductRoutingRule.master_product_id == Product.id)
            .where(Product.is_master.is_(True))
            .order_by(
                ProductRoutingRule.master_product_id.asc(),
                ProductRoutingRule.priority.asc(),
            )
        )
        if master_id is not None:
            query = query.where(ProductRoutingRule.master_product_id == master_id)

        rules = list(self.db.scalars(query).all())
        results: list[AdminRouteHealthDiagnosticResponse] = []

        for rule in rules:
            master = rule.master_product
            child = rule.child_product
            if master is None or child is None:
                continue

            profit_breakdown = self.calculate_route_profitability(master, child, quantity=1)
            route_status, status_reason = self.classify_route_status(
                master, child, rule, profit_breakdown.is_profitable
            )

            cap = effective_svc.get_effective_capacity(child, live=False, allow_hidden=True)
            prov_name = child.provider.name if child.provider else "Unknown"
            prov_active = bool(child.provider.is_active) if child.provider else False

            results.append(
                AdminRouteHealthDiagnosticResponse(
                    master_product_id=master.id,
                    master_name=master.name,
                    child_product_id=child.id,
                    child_name=child.name,
                    priority=rule.priority,
                    is_enabled=rule.is_enabled,
                    provider_id=child.provider_id,
                    provider_name=prov_name,
                    provider_active=prov_active,
                    child_active=child.is_active,
                    availability=child.availability,
                    capacity=cap.effective_quantity,
                    supplier_cost=profit_breakdown.supplier_cost,
                    customer_price=profit_breakdown.customer_price,
                    payment_fee=profit_breakdown.payment_fee,
                    risk_reserve=profit_breakdown.risk_reserve,
                    minimum_required_profit=profit_breakdown.minimum_required_profit,
                    projected_profit=profit_breakdown.projected_profit,
                    is_profitable=profit_breakdown.is_profitable,
                    route_status=route_status,
                    status_reason=status_reason,
                )
            )

        return results

    # -----------------------------------------------------------------------
    # 4. Master Health Summary
    # -----------------------------------------------------------------------

    def get_master_health_summary(
        self, master_id: int | None = None
    ) -> list[AdminMasterHealthSummaryResponse]:
        """Aggregate operational health for Master Products.

        Allows operations to identify degraded groups quickly (e.g. all routes unprofitable or unavailable).
        """
        from .product_routing import ProductRoutingService

        routing_svc = ProductRoutingService(self.db, self.settings)

        query = (
            select(Product)
            .where(Product.is_master.is_(True), Product.is_active.is_(True))
            .order_by(Product.id.asc())
        )
        if master_id is not None:
            query = query.where(Product.id == master_id)

        masters = list(self.db.scalars(query).all())
        summaries: list[AdminMasterHealthSummaryResponse] = []

        for master in masters:
            master_cap = routing_svc.get_master_capacity(master, live=False)
            route_diags = self.get_route_diagnostics(master_id=master.id)

            enabled_count = sum(1 for r in route_diags if r.is_enabled)
            eligible_count = sum(1 for r in route_diags if r.route_status == ROUTE_STATUS_ELIGIBLE)
            unprofitable_count = sum(1 for r in route_diags if r.route_status == ROUTE_STATUS_UNPROFITABLE)
            unavailable_count = sum(1 for r in route_diags if r.route_status == ROUTE_STATUS_UNAVAILABLE)
            disabled_count = sum(1 for r in route_diags if r.route_status == ROUTE_STATUS_DISABLED)

            summaries.append(
                AdminMasterHealthSummaryResponse(
                    master_id=master.id,
                    master_name=master.name,
                    customer_price=master.customer_price,
                    aggregate_capacity=master_cap.effective_quantity,
                    enabled_routes=enabled_count,
                    eligible_routes=eligible_count,
                    unprofitable_routes=unprofitable_count,
                    unavailable_routes=unavailable_count,
                    disabled_routes=disabled_count,
                )
            )

        return summaries

    # -----------------------------------------------------------------------
    # 5. Capacity Health & Mismatch Detection
    # -----------------------------------------------------------------------

    def detect_capacity_health(
        self, master_id: int | None = None
    ) -> list[AdminCapacityHealthItemResponse]:
        """Compare master advertised/available capacity against sum of eligible child capacities.

        Flags CAPACITY_MISMATCH if they diverge.
        """
        from .effective_capacity import EffectiveCapacityService
        from .product_routing import ProductRoutingService

        effective_svc = EffectiveCapacityService(self.db, self.settings)
        routing_svc = ProductRoutingService(self.db, self.settings)

        query = (
            select(Product)
            .where(Product.is_master.is_(True), Product.is_active.is_(True))
            .order_by(Product.id.asc())
        )
        if master_id is not None:
            query = query.where(Product.id == master_id)

        masters = list(self.db.scalars(query).all())
        results: list[AdminCapacityHealthItemResponse] = []

        for master in masters:
            master_cap = routing_svc.get_master_capacity(master, live=False)
            advertised = master_cap.effective_quantity

            # Sum of eligible child effective capacities
            candidates = routing_svc.get_routing_candidates(master)
            sum_eligible = 0
            for child in candidates:
                child_cap = effective_svc.get_effective_capacity(child, live=False, allow_hidden=True)
                if child_cap.effective_quantity > 0 and routing_svc.is_candidate_profitable(master, child, 1):
                    sum_eligible += child_cap.effective_quantity

            # Check manual stock override
            meta = master.product_metadata or {}
            stock_override = meta.get("stock_override")

            has_mismatch = False
            mismatch_type: str | None = None
            details: str | None = None

            if stock_override is not None:
                has_mismatch = True
                mismatch_type = "STOCK_OVERRIDE_ACTIVE"
                details = f"Master has manual stock_override={stock_override} while live aggregate is {sum_eligible}."
            elif advertised != sum_eligible:
                has_mismatch = True
                mismatch_type = "CAPACITY_MISMATCH"
                details = f"Advertised master capacity {advertised} != sum of eligible child capacities {sum_eligible}."

            results.append(
                AdminCapacityHealthItemResponse(
                    master_id=master.id,
                    master_name=master.name,
                    advertised_capacity=advertised,
                    sum_eligible_children_capacity=sum_eligible,
                    has_mismatch=has_mismatch,
                    mismatch_type=mismatch_type,
                    details=details,
                )
            )

        return results

    # -----------------------------------------------------------------------
    # 6. Fulfillment Health & UNKNOWN / Review Queue
    # -----------------------------------------------------------------------

    def get_fulfillment_review_queue(
        self, limit: int = 100
    ) -> list[AdminFulfillmentReviewItemResponse]:
        """Read-only operational queue of allocations requiring manual reconciliation.

        Covers:
          - UNKNOWN allocations (ambiguous upstream timeouts)
          - FULFILLMENT_REVIEW allocations
        Exposes order, supplier, and provider metadata for safe operator action.
        NEVER automatically retries.
        """
        allocations = list(
            self.db.scalars(
                select(OrderFulfillmentAllocation)
                .where(
                    OrderFulfillmentAllocation.status.in_(["UNKNOWN", "FULFILLMENT_REVIEW"])
                )
                .order_by(OrderFulfillmentAllocation.created_at.desc())
                .limit(limit)
            ).all()
        )

        items: list[AdminFulfillmentReviewItemResponse] = []
        for a in allocations:
            order = a.order
            master_id = order.product_id if order and order.product and order.product.is_master else None
            child_name = a.child_product.name if a.child_product else f"Child #{a.child_product_id}"
            prov_name = a.provider.name if a.provider else f"Provider #{a.provider_id}"

            items.append(
                AdminFulfillmentReviewItemResponse(
                    allocation_id=a.id,
                    order_id=a.order_id,
                    internal_order_id=order.internal_order_id if order else "unknown",
                    master_product_id=master_id,
                    child_product_id=a.child_product_id,
                    child_name=child_name,
                    provider_id=a.provider_id,
                    provider_name=prov_name,
                    supplier_order_id=a.supplier_order_id,
                    allocation_status=a.status,
                    failure_reason=a.failure_reason,
                    created_at=a.created_at,
                )
            )

        return items

    # -----------------------------------------------------------------------
    # 7. Duplicate / Suspicious Fulfillment Detection
    # -----------------------------------------------------------------------

    def detect_suspicious_fulfillments(
        self, limit: int = 100
    ) -> list[AdminSuspiciousFulfillmentItemResponse]:
        """Read-only financial safety monitor that identifies anomalies.

        Checks:
          1. Fulfilled quantity exceeding requested quantity.
          2. UNKNOWN followed by another supplier allocation for the same order.
          3. Repeated supplier_order_id across multiple allocations.

        DOES NOT automatically repair records — reports them for manual audit.
        """
        suspicious: list[AdminSuspiciousFulfillmentItemResponse] = []

        # Check 1: Fulfilled quantity > order.quantity
        orders_with_allocations = list(
            self.db.scalars(
                select(Order)
                .join(OrderFulfillmentAllocation, Order.id == OrderFulfillmentAllocation.order_id)
                .where(OrderFulfillmentAllocation.status == "FULFILLED")
                .distinct()
                .limit(limit)
            ).all()
        )

        for o in orders_with_allocations:
            fulfilled_allocs = [
                a for a in (o.fulfillment_allocations or []) if a.status == "FULFILLED"
            ]
            fulfilled_qty = sum(a.quantity for a in fulfilled_allocs)

            if fulfilled_qty > o.quantity:
                suspicious.append(
                    AdminSuspiciousFulfillmentItemResponse(
                        order_id=o.id,
                        internal_order_id=o.internal_order_id,
                        issue_type="FULFILLED_QUANTITY_EXCEEDED",
                        requested_quantity=o.quantity,
                        fulfilled_quantity=fulfilled_qty,
                        allocations_count=len(fulfilled_allocs),
                        details=(
                            f"Total fulfilled allocation quantity ({fulfilled_qty}) "
                            f"exceeds order requested quantity ({o.quantity})."
                        ),
                        allocations=[
                            {
                                "id": a.id,
                                "child_product_id": a.child_product_id,
                                "quantity": a.quantity,
                                "status": a.status,
                                "supplier_order_id": a.supplier_order_id,
                            }
                            for a in fulfilled_allocs
                        ],
                    )
                )

            # Check 2: UNKNOWN followed by another supplier allocation
            unknown_allocs = [
                a for a in (o.fulfillment_allocations or []) if a.status in ("UNKNOWN", "FULFILLMENT_REVIEW")
            ]
            if unknown_allocs and len(o.fulfillment_allocations or []) > len(unknown_allocs):
                # Verify if another allocation was created after or concurrently
                other_allocs = [a for a in (o.fulfillment_allocations or []) if a not in unknown_allocs]
                suspicious.append(
                    AdminSuspiciousFulfillmentItemResponse(
                        order_id=o.id,
                        internal_order_id=o.internal_order_id,
                        issue_type="UNKNOWN_WITH_CONCURRENT_ALLOCATION",
                        requested_quantity=o.quantity,
                        fulfilled_quantity=fulfilled_qty,
                        allocations_count=len(o.fulfillment_allocations or []),
                        details=(
                            f"Order has {len(unknown_allocs)} UNKNOWN/REVIEW allocation(s) along with "
                            f"{len(other_allocs)} other allocation(s). Possible upstream duplication risk."
                        ),
                        allocations=[
                            {
                                "id": a.id,
                                "child_product_id": a.child_product_id,
                                "quantity": a.quantity,
                                "status": a.status,
                                "supplier_order_id": a.supplier_order_id,
                            }
                            for a in (o.fulfillment_allocations or [])
                        ],
                    )
                )

        # Check 3: Repeated supplier_order_id across different allocations
        dup_query = (
            select(
                OrderFulfillmentAllocation.supplier_order_id,
                func.count(OrderFulfillmentAllocation.id).label("cnt"),
            )
            .where(
                OrderFulfillmentAllocation.supplier_order_id.is_not(None),
                OrderFulfillmentAllocation.supplier_order_id != "",
            )
            .group_by(OrderFulfillmentAllocation.supplier_order_id)
            .having(func.count(OrderFulfillmentAllocation.id) > 1)
            .limit(limit)
        )
        duplicates = self.db.execute(dup_query).all()

        for sup_order_id, count in duplicates:
            matching_allocs = list(
                self.db.scalars(
                    select(OrderFulfillmentAllocation).where(
                        OrderFulfillmentAllocation.supplier_order_id == sup_order_id
                    )
                ).all()
            )
            first_alloc = matching_allocs[0] if matching_allocs else None
            order = first_alloc.order if first_alloc else None

            suspicious.append(
                AdminSuspiciousFulfillmentItemResponse(
                    order_id=order.id if order else 0,
                    internal_order_id=order.internal_order_id if order else "unknown",
                    issue_type="REPEATED_SUPPLIER_ORDER_ID",
                    requested_quantity=order.quantity if order else 0,
                    fulfilled_quantity=sum(a.quantity for a in matching_allocs if a.status == "FULFILLED"),
                    allocations_count=len(matching_allocs),
                    details=(
                        f"Supplier order ID '{sup_order_id}' is shared across {count} separate allocation records."
                    ),
                    allocations=[
                        {
                            "id": a.id,
                            "order_id": a.order_id,
                            "child_product_id": a.child_product_id,
                            "quantity": a.quantity,
                            "status": a.status,
                            "supplier_order_id": a.supplier_order_id,
                        }
                        for a in matching_allocs
                    ],
                )
            )

        return suspicious

    # -----------------------------------------------------------------------
    # 8. Provider Operational Health
    # -----------------------------------------------------------------------

    def get_provider_health(self) -> list[AdminProviderHealthItemResponse]:
        """Aggregate operational fulfillment metrics for routing providers without external API calls."""
        # Find providers involved in master routes
        provider_ids = list(
            self.db.scalars(
                select(Product.provider_id)
                .join(ProductRoutingRule, Product.id == ProductRoutingRule.child_product_id)
                .distinct()
            ).all()
        )
        if not provider_ids:
            return []

        providers = list(
            self.db.scalars(
                select(Provider).where(Provider.id.in_(provider_ids)).order_by(Provider.name.asc())
            ).all()
        )

        cutoff = datetime.now(UTC) - timedelta(days=7)
        results: list[AdminProviderHealthItemResponse] = []

        for p in providers:
            # Query recent allocations
            allocs = list(
                self.db.scalars(
                    select(OrderFulfillmentAllocation).where(
                        OrderFulfillmentAllocation.provider_id == p.id,
                        OrderFulfillmentAllocation.created_at >= cutoff,
                    )
                ).all()
            )

            successes = sum(1 for a in allocs if a.status == "FULFILLED")
            failures = sum(1 for a in allocs if a.status == "FAILED")
            unknowns = sum(1 for a in allocs if a.status in ("UNKNOWN", "FULFILLMENT_REVIEW"))

            results.append(
                AdminProviderHealthItemResponse(
                    provider_id=p.id,
                    provider_name=p.name,
                    provider_slug=p.slug,
                    provider_active=p.is_active,
                    availability=p.is_active,
                    recent_successes=successes,
                    recent_failed_attempts=failures,
                    recent_unknown_attempts=unknowns,
                )
            )

        return results

    # -----------------------------------------------------------------------
    # 9. Complete Overview Diagnostic Snapshot
    # -----------------------------------------------------------------------

    def get_full_diagnostics_overview(
        self, master_id: int | None = None
    ) -> AdminGroupingDiagnosticsOverviewResponse:
        """Produce a complete, read-only operational health snapshot."""
        masters = self.get_master_health_summary(master_id=master_id)
        routes = self.get_route_diagnostics(master_id=master_id)
        capacity = self.detect_capacity_health(master_id=master_id)
        providers = self.get_provider_health()
        review_queue = self.get_fulfillment_review_queue(limit=50)
        suspicious = self.detect_suspicious_fulfillments(limit=50)

        return AdminGroupingDiagnosticsOverviewResponse(
            timestamp=datetime.now(UTC),
            active_masters_count=len(masters),
            master_summaries=masters,
            route_diagnostics=routes,
            capacity_health=capacity,
            provider_health=providers,
            fulfillment_review_queue=review_queue,
            suspicious_fulfillments=suspicious,
        )
