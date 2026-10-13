"""Product Routing Service — Waterfall Failover and Multi-Provider Routing Engine.

Coordinates the fulfillment of Master Products across multiple supplier child products:
  - Master Product: customer-facing storefront identity (is_master=True).
  - Child Products: supplier-backed products (store_visible=False, real provider_id).
  - Waterfall Failover: routes to Priority 1 first; if unavailable, out of stock, or
    rejected due to balance, cascades to Priority 2, 3, etc.
  - Multi-Quantity Policies:
      - Instant CDK: Strategy A (Sequential Split) across providers.
      - Team Invite: Strategy B (Batch Threshold) whole-batch routing to first capable provider.
  - Profit Protection: rejects candidate children whose supplier cost yields margin < min_profit.
  - Timeout Safety: ambiguous timeouts are NEVER automatically retried on fallback providers.
  - Normalized Audit: records every attempt and allocation in order_fulfillment_allocations.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..logging_config import log_event
from ..models import (
    Order,
    OrderFulfillmentAllocation,
    Product,
    ProductRoutingRule,
    Provider,
)
from ..pricing import calculate_profit, money
from ..providers.base import (
    AuthenticationError,
    InsufficientBalanceError,
    InvalidInputError,
    InvalidProductError,
    ProviderContractError,
    ProviderError,
    SupplierProvider,
)
from ..state_machine import OrderStatus

if TYPE_CHECKING:
    from .effective_capacity import EffectiveCapacity
    from .fulfillment import FulfillmentService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutingCandidate:
    """A viable child product candidate in the routing chain."""
    rule_id: int
    priority: int
    child_product: Product
    effective_quantity: int
    is_purchasable: bool
    unit_cost_egp: Decimal


@dataclass(frozen=True)
class AllocationSlice:
    """A planned fulfillment slice assigned to a specific child product."""
    child_product: Product
    quantity: int
    unit_cost_egp: Decimal
    total_cost_egp: Decimal


class ProductRoutingService:
    """Encapsulates waterfall failover, capacity aggregation, and split fulfillment."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # -----------------------------------------------------------------------
    # Classification & Candidate Discovery
    # -----------------------------------------------------------------------

    def is_team_invite(self, product: Product) -> bool:
        """True if the product uses stateful team-invite delivery requiring buyer inputs."""
        meta = product.product_metadata or {}
        supplier_raw = meta.get("supplier_raw") or {}
        reseller_type = str(supplier_raw.get("reseller_product_type") or "").strip().lower()
        delivery_type = str(product.delivery_type or "").strip().lower()
        return reseller_type == "team_invite" or delivery_type == "team_invite"

    def get_routing_candidates(self, master_product: Product) -> list[Product]:
        """Return active, enabled child products for a master product ordered by priority ASC."""
        prod_id = getattr(master_product, "id", None)
        if prod_id is None or not isinstance(prod_id, int):
            return []
        rules = list(
            self.db.scalars(
                select(ProductRoutingRule)
                .where(
                    ProductRoutingRule.master_product_id == prod_id,
                    ProductRoutingRule.is_enabled.is_(True),
                )
                .order_by(ProductRoutingRule.priority.asc(), ProductRoutingRule.id.asc())
            )
        )
        candidates: list[Product] = []
        for rule in rules:
            child = self.db.get(Product, rule.child_product_id)
            if child is None:
                continue
            # Rule: only consider active, available child products
            if not child.is_active or not child.availability:
                continue
            # Invariant: child's provider must be active
            if child.provider and not child.provider.is_active:
                continue
            setattr(child, "_is_routing_child", True)
            candidates.append(child)
        return candidates

    # -----------------------------------------------------------------------
    # Profitability Protection
    # -----------------------------------------------------------------------

    def is_candidate_profitable(
        self,
        master_product: Product,
        child_product: Product,
        quantity: int = 1,
    ) -> bool:
        """Verify that fulfilling quantity units via child_product meets minimum profit requirements."""
        from .catalog import resolve_final_price
        from .pricing_settings_service import PricingSettingsService

        if quantity <= 0:
            return False

        effective = PricingSettingsService(self.db).get_effective(self.settings)
        final_price = resolve_final_price(master_product)
        amount = money(final_price * quantity)
        child_supplier_cost = money(child_product.supplier_cost * quantity)
        payment_fee = money(amount * effective.gateway_fee_percent / Decimal("100"))
        risk_reserve = money(effective.risk_reserve * quantity)
        profit = calculate_profit(amount, child_supplier_cost, payment_fee, risk_reserve)
        min_profit = money(effective.min_profit)

        is_profitable = profit >= min_profit
        if not is_profitable:
            log_event(
                logger,
                "routing_candidate_unprofitable",
                master_product_id=master_product.id,
                child_product_id=child_product.id,
                profit=str(profit),
                min_profit=str(min_profit),
            )
        return is_profitable

    def is_master_profitable(self, master_product: Product, quantity: int = 1) -> bool:
        """True if there is at least one active candidate that can be sold profitably."""
        candidates = self.get_routing_candidates(master_product)
        for child in candidates:
            if self.is_candidate_profitable(master_product, child, quantity):
                return True
        return False

    # -----------------------------------------------------------------------
    # Master Capacity Aggregation
    # -----------------------------------------------------------------------

    def get_master_capacity(
        self,
        master_product: Product,
        quantity: int = 1,
        *,
        live: bool = False,
        allow_hidden: bool = False,
    ) -> EffectiveCapacity:
        """Aggregate effective capacity across all eligible active child products."""
        from .effective_capacity import (
            EffectiveCapacity,
            EffectiveCapacityService,
            REASON_OK,
            REASON_SUPPLIER_CAPACITY_ZERO,
        )

        effective_svc = EffectiveCapacityService(self.db, self.settings)
        candidates = self.get_routing_candidates(master_product)

        aggregate_stock = 0
        primary_cost_usdt: Decimal | None = None
        has_purchasable_child = False

        for idx, child in enumerate(candidates):
            # Compute child capacity (live bypass if requested)
            child_cap = effective_svc.get_effective_capacity(child, live=live, allow_hidden=True)
            if idx == 0 and child_cap.supplier_cost_usdt is not None:
                primary_cost_usdt = child_cap.supplier_cost_usdt

            # Only sum capacity for profitable child products
            if child_cap.effective_quantity > 0 and self.is_candidate_profitable(master_product, child, 1):
                aggregate_stock += child_cap.effective_quantity
                has_purchasable_child = True

        is_purchasable = (
            aggregate_stock > 0
            and has_purchasable_child
            and bool((master_product.store_visible or allow_hidden) and master_product.is_active)
        )
        effective_reason = REASON_OK if is_purchasable else REASON_SUPPLIER_CAPACITY_ZERO

        log_event(
            logger,
            "master_capacity",
            master_product_id=master_product.id,
            aggregate_capacity=aggregate_stock,
            is_purchasable=is_purchasable,
        )

        return EffectiveCapacity(
            product_id=master_product.id,
            product_name=master_product.name,
            supplier_product_id=master_product.supplier_product_id,
            funding_mode="ROUTED_MASTER",
            supplier_stock=aggregate_stock,
            supplier_available=aggregate_stock > 0,
            supplier_capacity=aggregate_stock,
            supplier_cost_usdt=primary_cost_usdt,
            financial_capacity=aggregate_stock,
            financial_trusted=True,
            effective_quantity=aggregate_stock,
            is_purchasable=is_purchasable,
            supplier_reason=None if is_purchasable else REASON_SUPPLIER_CAPACITY_ZERO,
            financial_reason=None,
            effective_reason=effective_reason,
        )

    # -----------------------------------------------------------------------
    # Multi-Quantity Allocation Planning
    # -----------------------------------------------------------------------

    def plan_fulfillment(
        self,
        master_product: Product,
        requested_quantity: int,
        *,
        live: bool = False,
    ) -> list[AllocationSlice]:
        """Generate planned allocation slices based on product type policy."""
        if requested_quantity <= 0:
            return []

        from .effective_capacity import EffectiveCapacityService
        effective_svc = EffectiveCapacityService(self.db, self.settings)
        candidates = self.get_routing_candidates(master_product)

        if self.is_team_invite(master_product):
            # Strategy B — Batch Threshold (Single Provider Whole Batch)
            for child in candidates:
                if not self.is_candidate_profitable(master_product, child, requested_quantity):
                    continue
                child_cap = effective_svc.get_effective_capacity(child, live=live, allow_hidden=True)
                if child_cap.effective_quantity >= requested_quantity:
                    return [
                        AllocationSlice(
                            child_product=child,
                            quantity=requested_quantity,
                            unit_cost_egp=child.supplier_cost,
                            total_cost_egp=money(child.supplier_cost * requested_quantity),
                        )
                    ]
            return []  # No single provider can fulfill full batch

        # Strategy A — Sequential Split (Instant CDK)
        remaining = requested_quantity
        slices: list[AllocationSlice] = []

        for child in candidates:
            if remaining <= 0:
                break
            child_cap = effective_svc.get_effective_capacity(child, live=live, allow_hidden=True)
            avail = child_cap.effective_quantity
            if avail <= 0:
                continue

            take_qty = min(remaining, avail)
            if not self.is_candidate_profitable(master_product, child, take_qty):
                continue

            slices.append(
                AllocationSlice(
                    child_product=child,
                    quantity=take_qty,
                    unit_cost_egp=child.supplier_cost,
                    total_cost_egp=money(child.supplier_cost * take_qty),
                )
            )
            remaining -= take_qty

        if remaining > 0:
            # Cannot fulfill the complete requested quantity
            return []
        return slices

    # -----------------------------------------------------------------------
    # Waterfall Fulfillment Execution
    # -----------------------------------------------------------------------

    def fulfill_master_order(
        self,
        order: Order,
        fulfillment_service: FulfillmentService,
    ) -> Order:
        """Execute runtime waterfall fulfillment for a master product order.

        Handles:
          - Idempotency / partial retry safety.
          - Multi-quantity CDK sequential split vs Team Invite batch routing.
          - Failover on InsufficientBalanceError and explicit out-of-stock.
          - Ambiguous timeout protection (transitions to FULFILLMENT_REVIEW without failover).
          - Accurate recording of order_fulfillment_allocations.
          - Automatic financial ledger update (actual supplier cost and profit).
        """
        # Step 1: Check existing allocations for idempotency / partial completion
        existing_allocations = list(order.fulfillment_allocations or [])
        already_fulfilled_qty = sum(
            a.quantity for a in existing_allocations if a.status == "FULFILLED"
        )
        if already_fulfilled_qty >= order.quantity:
            # Already fully fulfilled
            self._finalize_order_from_allocations(order, fulfillment_service)
            return order

        needed_qty = order.quantity - already_fulfilled_qty

        # Transition to FULFILLMENT_PROCESSING if currently PENDING
        if order.status == OrderStatus.FULFILLMENT_PENDING.value:
            fulfillment_service._transition(
                order, OrderStatus.FULFILLMENT_PROCESSING, "system", "FULFILLMENT_PROCESSING"
            )
            self.db.commit()

        candidates = self.get_routing_candidates(order.product)
        if not candidates:
            order.failure_reason = "No active supplier routing candidates found for master product."
            fulfillment_service._transition(
                order, OrderStatus.FULFILLMENT_REVIEW, "routing", "NO_ROUTING_CANDIDATES"
            )
            self.db.commit()
            return order

        is_ti = self.is_team_invite(order.product)

        if is_ti:
            return self._fulfill_team_invite_batch(order, fulfillment_service, candidates, needed_qty)
        return self._fulfill_cdk_sequential(order, fulfillment_service, candidates, needed_qty)

    def _fulfill_team_invite_batch(
        self,
        order: Order,
        fulfillment_service: FulfillmentService,
        candidates: list[Product],
        needed_qty: int,
    ) -> Order:
        """Strategy B: Team Invite whole-batch waterfall routing."""
        from .effective_capacity import EffectiveCapacityService
        effective_svc = EffectiveCapacityService(self.db, self.settings)

        for child in candidates:
            # 1. Profitability check
            if not self.is_candidate_profitable(order.product, child, needed_qty):
                continue

            # 2. Capacity pre-check
            child_cap = effective_svc.get_effective_capacity(child, live=True, allow_hidden=True)
            if child_cap.effective_quantity < needed_qty:
                log_event(
                    logger,
                    "routing_batch_insufficient_capacity",
                    order_id=order.internal_order_id,
                    child_product_id=child.id,
                    available=child_cap.effective_quantity,
                    requested=needed_qty,
                )
                continue

            # 3. Resolve supplier provider
            try:
                active_supplier, prov_slug = fulfillment_service.resolve_provider_for_provider_id(child.provider_id)
            except Exception as e:
                logger.error("Failed to resolve provider for child %s: %s", child.id, e)
                continue

            idempotency_key = f"{order.internal_order_id}-m{child.id}-ti"
            log_event(
                logger,
                "routing_candidate_selected",
                order_id=order.internal_order_id,
                master_product_id=order.product_id,
                child_product_id=child.id,
                provider_id=child.provider_id,
                slice_qty=needed_qty,
            )

            try:
                sup_id, internal_status, delivery_result = fulfillment_service._create_order_with_codes(
                    active_supplier,
                    prov_slug,
                    child.supplier_product_id,
                    needed_qty,
                    idempotency_key,
                    inputs=order.collected_inputs or None,
                )
            except Exception as exc:
                is_timeout = self._is_timeout_exception(exc)
                if is_timeout:
                    # AMBIGUOUS TIMEOUT: NEVER fail over to another provider!
                    self._record_allocation(
                        order=order,
                        child_product=child,
                        quantity=needed_qty,
                        status="UNKNOWN",
                        failure_reason=f"[AMBIGUOUS_TIMEOUT] {exc}",
                    )
                    order.failure_reason = (
                        f"[AMBIGUOUS_TIMEOUT] Supplier API timed out for provider '{prov_slug}'. "
                        "Order must not be auto-retried to prevent duplicate supplier fulfillment."
                    )
                    fulfillment_service._transition(
                        order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "AMBIGUOUS_TIMEOUT"
                    )
                    self.db.commit()
                    log_event(
                        logger,
                        "fulfillment_unknown",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        child_product_id=child.id,
                        provider_id=child.provider_id,
                    )
                    log_event(
                        logger,
                        "fulfillment_review",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        reason="AMBIGUOUS_TIMEOUT",
                    )
                    log_event(
                        logger,
                        "routing_timeout_blocked",
                        order_id=order.internal_order_id,
                        child_product_id=child.id,
                        provider_slug=prov_slug,
                    )
                    return order

                if isinstance(exc, (InsufficientBalanceError, InvalidProductError)):
                    # CONFIDENTLY SAFE RETRYABLE: supplier definitely did not fulfill
                    self._record_allocation(
                        order=order,
                        child_product=child,
                        quantity=needed_qty,
                        status="FAILED",
                        failure_reason=f"[{exc.__class__.__name__}] {exc}",
                    )
                    self.db.commit()
                    log_event(
                        logger,
                        "routing_candidate_failed",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        child_product_id=child.id,
                        provider_id=child.provider_id,
                        error=exc.__class__.__name__,
                    )
                    log_event(
                        logger,
                        "routing_fallback",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        failed_child_id=child.id,
                        reason=exc.__class__.__name__,
                    )
                    log_event(
                        logger,
                        "routing_waterfall_failover",
                        order_id=order.internal_order_id,
                        failed_child_id=child.id,
                        error=exc.__class__.__name__,
                    )
                    continue  # Try next candidate

                # Other terminal errors (e.g. InvalidInputError, AuthenticationError)
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=needed_qty,
                    status="FAILED",
                    failure_reason=str(exc),
                )
                order.failure_reason = f"[{exc.__class__.__name__}] {exc}"[:1000]
                fulfillment_service._transition(
                    order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "PROVIDER_TERMINAL_ERROR"
                )
                self.db.commit()
                return order

            # Handle supplier response status
            if internal_status in {"COMPLETED", "FULFILLED", "SUCCESS", "DELIVERED"}:
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=needed_qty,
                    supplier_order_id=sup_id,
                    status="FULFILLED",
                    delivery_result=delivery_result,
                )
                self._finalize_order_from_allocations(order, fulfillment_service)
                return order

            if internal_status in {"FAILED", "REJECTED", "CANCELLED"}:
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=needed_qty,
                    supplier_order_id=sup_id,
                    status="FAILED",
                    failure_reason=f"Supplier reported {internal_status}",
                )
                self.db.commit()
                continue  # Try next candidate

            # In-progress / Review status
            self._record_allocation(
                order=order,
                child_product=child,
                quantity=needed_qty,
                supplier_order_id=sup_id,
                status=internal_status,
                delivery_result=delivery_result,
            )
            self.db.commit()
            return order

        # If loop completed without fulfillment:
        order.failure_reason = "All supplier routing candidates failed or had insufficient batch capacity."
        fulfillment_service._transition(
            order, OrderStatus.FULFILLMENT_REVIEW, "routing", "CANDIDATES_EXHAUSTED"
        )
        self.db.commit()
        return order

    def _fulfill_cdk_sequential(
        self,
        order: Order,
        fulfillment_service: FulfillmentService,
        candidates: list[Product],
        needed_qty: int,
    ) -> Order:
        """Strategy A: Instant CDK sequential split across providers."""
        from .effective_capacity import EffectiveCapacityService
        effective_svc = EffectiveCapacityService(self.db, self.settings)

        remaining_qty = needed_qty

        for child in candidates:
            if remaining_qty <= 0:
                break

            child_cap = effective_svc.get_effective_capacity(child, live=True, allow_hidden=True)
            avail = child_cap.effective_quantity
            if avail <= 0:
                continue

            slice_qty = min(remaining_qty, avail)
            if not self.is_candidate_profitable(order.product, child, slice_qty):
                continue

            try:
                active_supplier, prov_slug = fulfillment_service.resolve_provider_for_provider_id(child.provider_id)
            except Exception as e:
                logger.error("Failed to resolve provider for child %s: %s", child.id, e)
                continue

            idempotency_key = f"{order.internal_order_id}-m{child.id}-q{slice_qty}"
            log_event(
                logger,
                "routing_candidate_selected",
                order_id=order.internal_order_id,
                master_product_id=order.product_id,
                child_product_id=child.id,
                provider_id=child.provider_id,
                slice_qty=slice_qty,
            )

            try:
                sup_id, internal_status, delivery_result = fulfillment_service._create_order_with_codes(
                    active_supplier,
                    prov_slug,
                    child.supplier_product_id,
                    slice_qty,
                    idempotency_key,
                    inputs=None,
                )
            except Exception as exc:
                if self._is_timeout_exception(exc):
                    # AMBIGUOUS TIMEOUT: Stop waterfall to prevent double-fulfillment
                    self._record_allocation(
                        order=order,
                        child_product=child,
                        quantity=slice_qty,
                        status="UNKNOWN",
                        failure_reason=f"[AMBIGUOUS_TIMEOUT] {exc}",
                    )
                    order.failure_reason = (
                        f"[AMBIGUOUS_TIMEOUT] Supplier API timed out for provider '{prov_slug}'. "
                        "Fulfillment halted to prevent double-charging."
                    )
                    fulfillment_service._transition(
                        order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "AMBIGUOUS_TIMEOUT"
                    )
                    self.db.commit()
                    log_event(
                        logger,
                        "fulfillment_unknown",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        child_product_id=child.id,
                        provider_id=child.provider_id,
                    )
                    log_event(
                        logger,
                        "fulfillment_review",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        reason="AMBIGUOUS_TIMEOUT",
                    )
                    return order

                if isinstance(exc, (InsufficientBalanceError, InvalidProductError)):
                    # Safe failover
                    self._record_allocation(
                        order=order,
                        child_product=child,
                        quantity=slice_qty,
                        status="FAILED",
                        failure_reason=f"[{exc.__class__.__name__}] {exc}",
                    )
                    self.db.commit()
                    log_event(
                        logger,
                        "routing_candidate_failed",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        child_product_id=child.id,
                        provider_id=child.provider_id,
                        error=exc.__class__.__name__,
                    )
                    log_event(
                        logger,
                        "routing_fallback",
                        order_id=order.internal_order_id,
                        master_product_id=order.product_id,
                        failed_child_id=child.id,
                        reason=exc.__class__.__name__,
                    )
                    log_event(
                        logger,
                        "routing_cdk_slice_failover",
                        order_id=order.internal_order_id,
                        failed_child_id=child.id,
                        slice_qty=slice_qty,
                    )
                    continue

                # Other errors: record failure and stop
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=slice_qty,
                    status="FAILED",
                    failure_reason=str(exc),
                )
                order.failure_reason = f"[{exc.__class__.__name__}] {exc}"[:1000]
                fulfillment_service._transition(
                    order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "PROVIDER_ERROR"
                )
                self.db.commit()
                return order

            if internal_status in {"COMPLETED", "FULFILLED", "SUCCESS", "DELIVERED"}:
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=slice_qty,
                    supplier_order_id=sup_id,
                    status="FULFILLED",
                    delivery_result=delivery_result,
                )
                self.db.commit()
                remaining_qty -= slice_qty
            elif internal_status in {"FAILED", "REJECTED", "CANCELLED"}:
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=slice_qty,
                    supplier_order_id=sup_id,
                    status="FAILED",
                    failure_reason=f"Supplier rejected slice with status {internal_status}",
                )
                self.db.commit()
                continue
            else:
                # In-progress / Pending slice
                self._record_allocation(
                    order=order,
                    child_product=child,
                    quantity=slice_qty,
                    supplier_order_id=sup_id,
                    status=internal_status,
                    delivery_result=delivery_result,
                )
                self.db.commit()
                return order

        # Check final outcome
        if remaining_qty == 0:
            self._finalize_order_from_allocations(order, fulfillment_service)
            return order

        order.failure_reason = (
            f"All routing candidates exhausted or unprofitable. Unable to fulfill full quantity. Remaining: {remaining_qty}/{order.quantity}"
        )
        fulfillment_service._transition(
            order, OrderStatus.FULFILLMENT_REVIEW, "routing", "CANDIDATES_EXHAUSTED"
        )
        self.db.commit()
        return order

    # -----------------------------------------------------------------------
    # Helper Methods
    # -----------------------------------------------------------------------

    def _is_timeout_exception(self, exc: Exception) -> bool:
        """Classify whether an exception represents an ambiguous upstream network timeout."""
        msg = str(exc).lower()
        exc_type = exc.__class__.__name__.lower()
        return "timeout" in msg or "timeout" in exc_type

    def _record_allocation(
        self,
        order: Order,
        child_product: Product,
        quantity: int,
        status: str,
        supplier_order_id: str | None = None,
        delivery_result: dict[str, Any] | None = None,
        failure_reason: str | None = None,
    ) -> OrderFulfillmentAllocation:
        """Persist a normalized OrderFulfillmentAllocation record."""
        unit_cost = money(child_product.supplier_cost)
        total_cost = money(unit_cost * quantity)

        alloc = OrderFulfillmentAllocation(
            order=order,
            order_id=order.id,
            child_product_id=child_product.id,
            provider_id=child_product.provider_id,
            quantity=quantity,
            unit_cost=unit_cost,
            total_cost=total_cost,
            supplier_order_id=supplier_order_id,
            status=status,
            delivery_result=delivery_result,
            failure_reason=failure_reason,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        self.db.add(alloc)
        self.db.flush()
        if order.fulfillment_allocations is not None and alloc not in order.fulfillment_allocations:
            order.fulfillment_allocations.append(alloc)
        return alloc

    def _finalize_order_from_allocations(
        self,
        order: Order,
        fulfillment_service: FulfillmentService,
    ) -> None:
        """Assemble all fulfilled allocations, combine keys, update accounting, and mark FULFILLED."""
        allocations = list(order.fulfillment_allocations or [])
        if not allocations:
            allocations = list(
                self.db.scalars(
                    select(OrderFulfillmentAllocation).where(
                        OrderFulfillmentAllocation.order_id == order.id
                    )
                )
            )
        fulfilled_allocs = [a for a in allocations if a.status == "FULFILLED"]

        all_codes: list[str] = []
        instructions: list[str] = []
        actual_total_cost = Decimal("0.00")

        for alloc in fulfilled_allocs:
            actual_total_cost += alloc.total_cost
            if alloc.delivery_result:
                codes = alloc.delivery_result.get("codes") or []
                all_codes.extend([str(c) for c in codes])
                instr = alloc.delivery_result.get("delivery_instructions")
                if instr and instr not in instructions:
                    instructions.append(str(instr))

        combined_delivery: dict[str, Any] = {
            "codes": all_codes,
            "code_count": len(all_codes),
        }
        if instructions:
            combined_delivery["delivery_instructions"] = "\n".join(instructions)

        # Update order financials based on actual fulfilled suppliers
        order.supplier_cost = actual_total_cost
        order.gross_profit = money(order.customer_amount - actual_total_cost)
        order.net_profit = calculate_profit(
            order.customer_amount, actual_total_cost, order.payment_fee, order.risk_reserve
        )
        order.delivery_result = combined_delivery
        order.fulfilled_at = order.fulfilled_at or datetime.now(UTC)
        order.failure_reason = None

        if order.status != OrderStatus.FULFILLED.value:
            fulfillment_service._transition(
                order, OrderStatus.FULFILLED, "routing", "ORDER_FULFILLED"
            )

        self.db.commit()

        # Send customer notification if notification service is available
        if fulfillment_service.notifications:
            from .fulfillment import _build_delivery_message
            msg = _build_delivery_message(combined_delivery)
            fulfillment_service.notifications.notify(order, "ORDER_COMPLETED", msg)
