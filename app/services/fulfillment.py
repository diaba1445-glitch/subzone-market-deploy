from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..logging_config import log_event
from ..models import AuditLog, Order, SupplierOrder, SupplierTransaction
from ..pricing import calculate_profit, money
from ..providers.base import ProviderError, SupplierProvider
from ..state_machine import OrderStatus, validate_transition
from .notifications import NotificationService

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Internal supplier order statuses (uppercase — these are our internal values,
# not InsightX raw strings). InsightXProvider.map_supplier_status() normalises
# raw supplier strings to these uppercase values.
#
# CRITICAL FIX (Phase 0.7 / GAP 2):
#   The earlier version compared result.status against lowercase strings
#   ("completed", "fulfilled", etc.).  InsightXProvider returns UPPERCASE
#   internal statuses ("COMPLETED", "FAILED", etc.) via map_supplier_status().
#   That mismatch meant every InsightX order would loop in FULFILLMENT_PROCESSING
#   forever.  The check below uses the correct uppercase constants.
# ---------------------------------------------------------------------------

_SUCCESS_STATUSES  = {"COMPLETED", "FULFILLED", "SUCCESS", "DELIVERED"}
_FAILURE_STATUSES  = {"FAILED", "REJECTED", "CANCELLED"}
# Anything else (PENDING, PROCESSING, UNKNOWN) is treated as in-progress.


def _build_delivery_message(delivery_result: dict[str, Any]) -> str:
    """Build the Telegram delivery message from stored delivery data.

    Codes are sensitive — never log them. This function produces the
    branded customer-facing text that the notification service will send.
    """
    codes: list[str] = delivery_result.get("codes") or []
    if not codes:
        return "✅ Your order is ready!\n\nUse My Orders to view your delivery."
    formatted = "\n".join(f"  🔑 `{code}`" for code in codes)
    return (
        "✅ Your digital product is ready!\n\n"
        f"{formatted}\n\n"
        "Please keep your activation code(s) safe.\n"
        "Contact Support if you have any issues."
    )


class FulfillmentService:
    _locks: dict[int, threading.Lock] = {}
    _locks_guard = threading.Lock()

    def __init__(self, db: Session, supplier: SupplierProvider, settings: Settings, notifications: NotificationService | None = None) -> None:
        self.db = db
        self.supplier = supplier
        self.settings = settings
        self.notifications = notifications

    @classmethod
    def _lock_for(cls, order_id: int) -> threading.Lock:
        with cls._locks_guard:
            return cls._locks.setdefault(order_id, threading.Lock())

    # ------------------------------------------------------------------
    # Delivery code extraction (GAP 3)
    # ------------------------------------------------------------------

    def _create_order_with_codes(
        self, supplier_product_id: str, quantity: int, idempotency_key: str
    ) -> tuple[str | None, str, dict[str, Any] | None]:
        """Place a supplier order and extract delivery codes when available.

        Returns (supplier_order_id, internal_status, delivery_result_or_None).

        If the supplier is InsightXProvider and the order is COMPLETED, the
        actual activation codes are extracted from the typed response and stored
        in delivery_result["codes"].  This is the ONLY place where codes are
        read — they are never logged.

        For any other SupplierProvider that only implements create_order(),
        falls back to the generic SupplierOrderResult (codes will not be present).
        """
        # Try typed interface (InsightXProvider and future providers with it)
        if hasattr(self.supplier, "create_order_typed"):
            try:
                from ..providers.insightx import InsightXOrder
                typed_order: InsightXOrder = self.supplier.create_order_typed(  # type: ignore[attr-defined]
                    supplier_product_id, quantity, idempotency_key
                )
                delivery_result: dict[str, Any] | None = None
                if typed_order.delivery is not None:
                    # Store code_count only in the safe log path; never log the codes themselves
                    delivery_result = {
                        "code_count": typed_order.delivery.code_count,
                        "codes": typed_order.delivery.codes,  # persisted to DB; NOT logged
                        "supplier_order_id": typed_order.supplier_order_id,
                        "unit_price_usdt": str(typed_order.unit_price_usdt),
                    }
                return typed_order.supplier_order_id, typed_order.internal_status, delivery_result
            except Exception:
                # If typed interface fails for any reason, fall through to generic
                logger.warning("insightx_typed_order_failed_falling_back_to_generic")

        # Generic path — codes not available
        result = self.supplier.create_order(supplier_product_id, quantity, idempotency_key)
        return result.supplier_order_id, result.status.upper(), result.delivery_result

    def fulfill_order(self, order_id: int) -> Order:
        with self._lock_for(order_id):
            # Step 1: Lock the Order row alone — no joins.
            # PostgreSQL does not allow FOR UPDATE on the nullable side of a LEFT OUTER
            # JOIN, which is what joinedload() generates for optional relationships
            # (Payment | None, SupplierOrder | None).  SQLite silently accepts this
            # combination, so the local test suite never surfaced the error.
            order = self.db.scalar(
                select(Order).where(Order.id == order_id).with_for_update()
            )
            if order is None:
                raise ValueError("Order not found")
            # Step 2: Reload with eager relationships — no FOR UPDATE needed here.
            # The row-level lock acquired above prevents concurrent fulfillment.
            order = self.db.scalar(
                select(Order)
                .options(
                    joinedload(Order.product),
                    joinedload(Order.user),
                    joinedload(Order.payment),
                    joinedload(Order.supplier_order),
                )
                .where(Order.id == order_id)
            )
            if order is None:
                raise ValueError("Order not found")
            if order.status == OrderStatus.FULFILLED.value:
                return order
            if order.status not in {OrderStatus.FULFILLMENT_PENDING.value, OrderStatus.FULFILLMENT_PROCESSING.value}:
                return order
            if order.payment is None or order.payment.status != "COMPLETED":
                return order

            if order.supplier_order and order.supplier_order.status == "FULFILLED":
                order.delivery_result = order.supplier_order.delivery_result
                order.fulfilled_at = order.fulfilled_at or order.supplier_order.fulfilled_at or datetime.now(UTC)
                if order.status == OrderStatus.FULFILLMENT_PENDING.value:
                    self._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "reconciler", "FULFILLMENT_PROCESSING")
                if order.status == OrderStatus.FULFILLMENT_PROCESSING.value:
                    self._transition(order, OrderStatus.FULFILLED, "reconciler", "SUPPLIER_ORDER_FULFILLED")
                if self.db.scalar(select(SupplierTransaction).where(SupplierTransaction.supplier_order_id == order.supplier_order.id)) is None:
                    self.db.add(SupplierTransaction(order_id=order.id, supplier_order_id=order.supplier_order.id, amount=order.supplier_order.supplier_cost, currency=order.currency, status="COMPLETED"))
                self.db.commit()
                return order

            current_cost = money(order.product.supplier_cost * order.quantity)
            current_profit = calculate_profit(order.customer_amount, current_cost, order.payment_fee, order.risk_reserve)
            if current_profit < money(self.settings.min_profit):
                if order.status != OrderStatus.FULFILLMENT_REVIEW.value:
                    self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "margin-protection", "FULFILLMENT_REVIEW")
                order.failure_reason = "Current margin is below the configured minimum"
                self.db.commit()
                return order

            supplier_order = self.db.scalar(select(SupplierOrder).where(SupplierOrder.order_id == order.id).with_for_update())
            if supplier_order is None:
                supplier_order = SupplierOrder(order_id=order.id, idempotency_key=order.internal_order_id, supplier_cost=current_cost, status="PENDING")
                self.db.add(supplier_order)
                self.db.flush()
            elif supplier_order.supplier_order_id is None and supplier_order.status == "CREATE_IN_PROGRESS":
                updated_at = supplier_order.updated_at
                if updated_at and updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=UTC)
                if updated_at and (datetime.now(UTC) - updated_at).total_seconds() < 600:
                    self.db.commit()
                    return order
            if order.status == OrderStatus.FULFILLMENT_PENDING.value:
                self._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "system", "FULFILLMENT_PROCESSING")
            if supplier_order.supplier_order_id is None:
                supplier_order.status = "CREATE_IN_PROGRESS"
            self.db.commit()

            try:
                if supplier_order.supplier_order_id:
                    # Existing order — fetch status via generic interface
                    result = self.supplier.get_order(supplier_order.supplier_order_id)
                    supplier_id = result.supplier_order_id
                    internal_status = result.status.upper()
                    delivery_result = result.delivery_result
                else:
                    # New order — use typed interface when available to get codes
                    supplier_id, internal_status, delivery_result = self._create_order_with_codes(
                        order.product.supplier_product_id, order.quantity, order.internal_order_id
                    )
            except Exception as exc:
                supplier_order.status = "UNKNOWN"
                order.failure_reason = str(exc)[:1000]
                if order.status == OrderStatus.FULFILLMENT_PROCESSING.value:
                    self._transition(order, OrderStatus.FULFILLMENT_PENDING, "supplier", "FULFILLMENT_FAILED")
                self.db.commit()
                log_event(logger, "FULFILLMENT_FAILED", order_id=order.internal_order_id, error=exc.__class__.__name__)
                return order

            # Update supplier order record — NEVER log delivery_result (may contain codes)
            supplier_order.supplier_response = {
                "supplier_order_id": supplier_id,
                "internal_status": internal_status,
                # Store code_count only (safe to log), not actual codes
                "code_count": (delivery_result or {}).get("code_count"),
            }
            # Store codes in delivery_result (persisted to DB — NOT written to logs)
            supplier_order.delivery_result = delivery_result
            supplier_order.status = internal_status
            if supplier_id:
                supplier_order.supplier_order_id = supplier_id

            # GAP 2 FIX: compare against UPPERCASE internal status values
            if internal_status in _SUCCESS_STATUSES:
                supplier_order.status = "FULFILLED"
                supplier_order.fulfilled_at = datetime.now(UTC)
                order.delivery_result = delivery_result
                order.fulfilled_at = datetime.now(UTC)
                order.failure_reason = None
                self._transition(order, OrderStatus.FULFILLED, "supplier", "SUPPLIER_ORDER_FULFILLED")
                if self.db.scalar(select(SupplierTransaction).where(SupplierTransaction.supplier_order_id == supplier_order.id)) is None:
                    self.db.add(SupplierTransaction(order_id=order.id, supplier_order_id=supplier_order.id, amount=supplier_order.supplier_cost, currency=order.currency, status="COMPLETED"))
                self.db.commit()
                # Safe log — code_count only, never the actual codes
                log_event(logger, "SUPPLIER_ORDER_FULFILLED",
                          order_id=order.internal_order_id,
                          supplier_order_id=supplier_id,
                          code_count=(delivery_result or {}).get("code_count", 0))
                if self.notifications:
                    # GAP 3 FIX: deliver actual codes to the owning user
                    msg = _build_delivery_message(delivery_result or {})
                    self.notifications.notify(order, "ORDER_COMPLETED", msg)
            elif internal_status in _FAILURE_STATUSES:
                order.failure_reason = "Supplier rejected or failed the order"
                self._transition(order, OrderStatus.FULFILLMENT_PENDING, "supplier", "FULFILLMENT_FAILED")
                self.db.commit()
            else:
                # PENDING / PROCESSING / UNKNOWN — leave in current state for polling
                self.db.commit()
            return order

    def retry_order(self, order_id: int) -> Order:
        order = self.db.get(Order, order_id)
        if order is None:
            raise ValueError("Order not found")
        if order.status in {OrderStatus.FULFILLMENT_REVIEW.value, OrderStatus.FAILED.value}:
            if order.status == OrderStatus.FAILED.value and order.payment_confirmed_at is None:
                raise ValueError("Cannot retry an order that was never paid")
            self._transition(order, OrderStatus.FULFILLMENT_PENDING, "admin", "FULFILLMENT_RETRY")
            order.failure_reason = None
            self.db.commit()
        return self.fulfill_order(order_id)

    def _transition(self, order: Order, target: OrderStatus, actor_id: str, event_type: str) -> None:
        if order.status == target.value:
            return
        old = order.status
        validate_transition(old, target)
        order.status = target.value
        self.db.add(AuditLog(order_id=order.id, actor_type="system", actor_id=actor_id, event_type=event_type, from_state=old, to_state=target.value))
