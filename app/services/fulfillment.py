from __future__ import annotations

from decimal import Decimal
import logging
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..logging_config import log_event
from ..models import (
    AuditLog,
    GiveawayWinner,
    Order,
    Payment,
    Provider as ProviderRow,
    SupplierOrder,
    SupplierTransaction,
    UserWallet,
    WalletTransaction,
)
from ..pricing import calculate_profit, money
from ..providers.base import (
    AuthenticationError,
    InsufficientBalanceError,
    InputCorrectionCapable,
    InvalidInputError,
    InvalidProductError,
    ProviderError,
    SupplierProvider,
)
from ..providers.registry import get_supplier_provider
from ..state_machine import FundingMode, OrderFundingStatus, OrderStatus, validate_transition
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
# REVIEW: supplier-reported state requiring admin action (e.g. insufficient
# balance, invalid buyer input). Transitions order to FULFILLMENT_REVIEW.
_REVIEW_STATUSES   = {"REVIEW"}
# Supplier-reported failures tolerated before the order is parked for admin review.
_MAX_SUPPLIER_FAILURES = 3
# Anything else (PENDING, PROCESSING, UNKNOWN) is treated as in-progress.


def sanitize_delivery_code(code: str) -> str:
    """Sanitize a delivery code or URL by trimming and stripping accidental wrapping quotes/backticks."""
    cleaned = str(code).strip()

    # Remove accidental wrapping quotes/backticks.
    if (
        len(cleaned) >= 2
        and cleaned[0] == cleaned[-1]
        and cleaned[0] in {"`", "'", '"'}
    ):
        cleaned = cleaned[1:-1].strip()

    # URLs should have any trailing accidental quotes/backticks stripped
    if cleaned.startswith(("http://", "https://")):
        cleaned = cleaned.rstrip("'`\"")

    return cleaned


def _format_delivery_code(code: str) -> str:
    cleaned = sanitize_delivery_code(code)

    # URLs should remain plain so Telegram can make them clickable.
    if cleaned.startswith(("http://", "https://")):
        return f"  🔑 {cleaned}"

    # Traditional activation/license codes remain monospace.
    return f"  🔑 `{cleaned}`"


def _build_delivery_message(delivery_result: dict[str, Any]) -> str:
    """Build the Telegram delivery message from stored delivery data.

    Codes are sensitive — never log them. This function produces the
    branded customer-facing text that the notification service will send.
    Supports codes, delivery_instructions, or both.
    """
    codes: list[str] = delivery_result.get("codes") or []
    raw_instructions: Any = delivery_result.get("delivery_instructions")
    delivery_instructions: str | None = str(raw_instructions).strip() if raw_instructions else None
    if not delivery_instructions:
        delivery_instructions = None

    if codes and delivery_instructions:
        formatted = "\n".join(_format_delivery_code(code) for code in codes)
        return (
            "✅ Your digital product is ready!\n\n"
            f"{formatted}\n\n"
            f"📋 Delivery Instructions:\n{delivery_instructions}\n\n"
            "Please keep your activation code(s) safe.\n"
            "Contact Support if you have any issues."
        )
    elif codes:
        formatted = "\n".join(_format_delivery_code(code) for code in codes)
        return (
            "✅ Your digital product is ready!\n\n"
            f"{formatted}\n\n"
            "Please keep your activation code(s) safe.\n"
            "Contact Support if you have any issues."
        )
    elif delivery_instructions:
        return (
            "✅ Your digital product is ready!\n\n"
            f"📋 Delivery Instructions:\n{delivery_instructions}\n\n"
            "Contact Support if you have any issues."
        )
    return "✅ Your order is ready!\n\nUse My Orders to view your delivery."



class FulfillmentService:
    _locks: dict[int, threading.Lock] = {}
    _locks_guard = threading.Lock()

    def __init__(
        self,
        db: Session,
        supplier: SupplierProvider | None = None,
        settings: Settings | None = None,
        notifications: NotificationService | None = None,
    ) -> None:
        self.db = db
        self.supplier = supplier      # None = self-resolving via ProviderRegistry
        self.settings = settings or Settings()
        self.notifications = notifications

    @classmethod
    def _lock_for(cls, order_id: int) -> threading.Lock:
        with cls._locks_guard:
            return cls._locks.setdefault(order_id, threading.Lock())

    # ------------------------------------------------------------------
    # Delivery code extraction (GAP 3)
    # ------------------------------------------------------------------

    def resolve_provider_for_provider_id(
        self, provider_id: int
    ) -> tuple[SupplierProvider, str]:
        """Return (active_supplier, provider_slug) for the given provider_id."""
        prov_row: ProviderRow | None = self.db.get(ProviderRow, provider_id)
        if self.supplier is not None:
            slug = prov_row.slug if prov_row is not None else "insightx"
            return self.supplier, slug

        if prov_row is None:
            raise ValueError(f"Unknown provider_id={provider_id}.")
        if self.settings is None:
            raise ValueError(
                "FulfillmentService.settings must be set when supplier is not injected."
            )
        return get_supplier_provider(prov_row, self.settings), prov_row.slug

    def _resolve_provider_for_order(
        self, supplier_order: SupplierOrder
    ) -> tuple[SupplierProvider, str]:
        """Return (active_supplier, provider_slug) for the given SupplierOrder.

        Provider identity is always determined from SupplierOrder.provider_id
        via the Provider DB row — never from duck-typing or hardcoded defaults.
        """
        return self.resolve_provider_for_provider_id(supplier_order.provider_id)

    def _create_order_with_codes(
        self,
        active_supplier: SupplierProvider,
        provider_slug: str,
        supplier_product_id: str,
        quantity: int,
        idempotency_key: str,
        inputs: dict[str, Any] | None = None,
    ) -> tuple[str | None, str, dict[str, Any] | None]:
        """Place a supplier order and extract delivery codes when available.

        Returns (supplier_order_id, internal_status, delivery_result_or_None).

        Provider routing is explicit via provider_slug — no duck-typing:
          provider_slug == "insightx" -> InsightX typed interface (create_order_typed)
          anything else               -> generic create_order() interface

        inputs: team_invite buyer inputs dict. Forwarded to the provider only
          when non-empty. CDK orders pass inputs=None and do not include the
          field in the request body at all.

        Codes and input values are NEVER logged — only code_count is written.
        """
        if provider_slug == "insightx" and hasattr(active_supplier, "create_order_typed"):
            # InsightX typed interface — preserves existing behavior exactly.
            # Codes and price are extracted from the strongly-typed InsightXOrder.
            from ..providers.insightx import InsightXOrder
            typed_order: InsightXOrder = active_supplier.create_order_typed(  # type: ignore[attr-defined]
                supplier_product_id, quantity, idempotency_key
            )
            delivery_result: dict[str, Any] | None = None
            if typed_order.delivery is not None:
                delivery_result = {
                    "code_count": typed_order.delivery.code_count,
                    "codes": typed_order.delivery.codes,  # persisted to DB; NOT logged
                    "supplier_order_id": typed_order.supplier_order_id,
                    "unit_price_usdt": str(typed_order.unit_price_usdt),
                }
            return typed_order.supplier_order_id, typed_order.internal_status, delivery_result

        # Generic path (Reseller API, FakeSupplier in tests, and future providers)
        # inputs is forwarded as a keyword arg; providers that don't need it ignore it.
        result = active_supplier.create_order(
            supplier_product_id, quantity, idempotency_key, inputs=inputs or None
        )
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
                    joinedload(Order.fulfillment_allocations),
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

            if order.fulfillment_source == "OWN_STOCK":
                from .own_stock import complete_own_stock_delivery

                delivery_result = complete_own_stock_delivery(self.db, order, order.product)
                if delivery_result is None:
                    order.failure_reason = "Reserved own stock is unavailable; admin review is required."
                    if order.status == OrderStatus.FULFILLMENT_PENDING.value:
                        self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "own-stock", "OWN_STOCK_UNAVAILABLE")
                    elif order.status == OrderStatus.FULFILLMENT_PROCESSING.value:
                        self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "own-stock", "OWN_STOCK_UNAVAILABLE")
                    self.db.commit()
                    return order

                order.delivery_result = delivery_result
                order.fulfilled_at = datetime.now(UTC)
                order.failure_reason = None
                if order.status == OrderStatus.FULFILLMENT_PENDING.value:
                    self._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "own-stock", "FULFILLMENT_PROCESSING")
                if order.status == OrderStatus.FULFILLMENT_PROCESSING.value:
                    self._transition(order, OrderStatus.FULFILLED, "own-stock", "OWN_STOCK_DELIVERED")
                self.db.commit()
                log_event(
                    logger,
                    "OWN_STOCK_ORDER_FULFILLED",
                    order_id=order.internal_order_id,
                    quantity=order.quantity,
                )
                if self.notifications:
                    self.notifications.notify(
                        order,
                        "ORDER_COMPLETED",
                        _build_delivery_message(delivery_result),
                    )
                return order

            # Product Grouping: Master product waterfall routing delegation
            if getattr(order.product, "is_master", False):
                from .product_routing import ProductRoutingService
                routing_svc = ProductRoutingService(self.db, self.settings)
                return routing_svc.fulfill_master_order(order, self)

            # Phase 5.1 — Fulfillment gate: BINANCE_JIT orders require FUNDED status.
            # PROVIDER_WALLET orders skip this check (funding_mode is never BINANCE_JIT).
            # The gate is centralized here so no caller path can bypass it.
            if order.funding_mode == FundingMode.BINANCE_JIT.value:
                if order.funding_status != OrderFundingStatus.FUNDED.value:
                    log_event(
                        logger,
                        "fulfillment_blocked_jit_not_funded",
                        order_id=order.internal_order_id,
                        funding_status=order.funding_status,
                    )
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
            is_giveaway = (order.payment is not None and order.payment.wallet_method in ("giveaway", "referral", "promocode"))
            if not is_giveaway and current_profit < money(self.settings.min_profit):
                if order.status != OrderStatus.FULFILLMENT_REVIEW.value:
                    self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "margin-protection", "FULFILLMENT_REVIEW")
                order.failure_reason = "Current margin is below the configured minimum"
                self.db.commit()
                return order

            supplier_order = self.db.scalar(select(SupplierOrder).where(SupplierOrder.order_id == order.id).with_for_update())
            if supplier_order is None:
                # CRITICAL: provider_id must be set explicitly from the product
                # BEFORE any supplier API call. Never rely on the DB DEFAULT.
                supplier_order = SupplierOrder(
                    order_id=order.id,
                    provider_id=order.product.provider_id,  # explicit — data-driven
                    idempotency_key=order.internal_order_id,
                    supplier_cost=current_cost,
                    status="PENDING",
                )
                self.db.add(supplier_order)
                self.db.flush()
            elif supplier_order.supplier_order_id is None and supplier_order.status == "CREATE_IN_PROGRESS":
                updated_at = supplier_order.updated_at
                if updated_at and updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=UTC)
                if updated_at and (datetime.now(UTC) - updated_at).total_seconds() < 600:
                    self.db.commit()
                    return order

            # Resolve the correct provider for THIS order's provider_id.
            # This happens AFTER supplier_order is loaded/created (provider_id is
            # set) and BEFORE any supplier network call. Provider identity is
            # always data-driven from supplier_order.provider_id -> Provider.slug.
            active_supplier, provider_slug = self._resolve_provider_for_order(supplier_order)

            if order.status == OrderStatus.FULFILLMENT_PENDING.value:
                self._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "system", "FULFILLMENT_PROCESSING")
            if supplier_order.supplier_order_id is None:
                supplier_order.status = "CREATE_IN_PROGRESS"
            self.db.commit()

            try:
                if supplier_order.supplier_order_id:
                    # Existing order — poll status through THIS order's provider
                    result = active_supplier.get_order(supplier_order.supplier_order_id)
                    supplier_id = result.supplier_order_id
                    internal_status = result.status.upper()
                    delivery_result = result.delivery_result
                else:
                    # New order — create through THIS order's provider.
                    # Pass collected_inputs for team_invite products; None for CDK.
                    buyer_inputs = order.collected_inputs or None
                    supplier_id, internal_status, delivery_result = self._create_order_with_codes(
                        active_supplier, provider_slug,
                        order.product.supplier_product_id, order.quantity, order.internal_order_id,
                        inputs=buyer_inputs,
                    )
            except (InsufficientBalanceError, InvalidInputError, InvalidProductError, AuthenticationError) as exc:
                # Terminal provider errors — must NOT be automatically retried.
                # Transition to FULFILLMENT_REVIEW so an admin must intervene.
                # failure_reason records the provider's explanation for the admin.
                supplier_order.status = "REVIEW"
                order.failure_reason = (
                    f"[{exc.__class__.__name__}] {exc}"[:1000]
                )
                self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "PROVIDER_TERMINAL_ERROR")
                self.db.commit()
                log_event(
                    logger, "FULFILLMENT_REVIEW",
                    order_id=order.internal_order_id,
                    provider_slug=provider_slug,
                    error_type=exc.__class__.__name__,
                    # error message safe to log (no API key, no codes)
                )
                return order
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
                order.awaiting_input_correction = False  # clear stale flag on success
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
                if self._supplier_failures_since_last_retry(order) + 1 >= _MAX_SUPPLIER_FAILURES:
                    # Stop polling a dead supplier order; an admin must retry or refund.
                    self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "SUPPLIER_FAILED_REVIEW")
                else:
                    self._transition(order, OrderStatus.FULFILLMENT_PENDING, "supplier", "FULFILLMENT_FAILED")
                self.db.commit()
            elif internal_status in _REVIEW_STATUSES:
                # REVIEW: supplier reported input_rejected for a team_invite order.
                # Non-retryable without corrected buyer input.
                # Set awaiting_input_correction=True so the bot can prompt the customer.
                # failure_reason records the error CLASS only — never the input value.
                order.failure_reason = "[INPUT_REJECTED] Supplier requires review: buyer input was rejected."
                order.awaiting_input_correction = True
                supplier_order.status = "REVIEW"
                self._transition(order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "SUPPLIER_REVIEW_REQUIRED")
                self.db.commit()
                log_event(
                    logger, "INPUT_REJECTED",
                    order_id=order.internal_order_id,
                    supplier_order_id=supplier_order.supplier_order_id,
                    provider_slug=provider_slug,
                    # NEVER log actual input field values here
                )
                # Notify the customer that correction is needed.
                if self.notifications:
                    self._notify_input_correction_required(order)
            else:
                # PENDING / PROCESSING / UNKNOWN — leave in current state for polling
                self.db.commit()
            return order

    def _supplier_failures_since_last_retry(self, order: Order) -> int:
        """Count FULFILLMENT_FAILED audits after the latest admin FULFILLMENT_RETRY (or ever)."""
        last_retry_id = self.db.scalar(
            select(func.max(AuditLog.id)).where(AuditLog.order_id == order.id, AuditLog.event_type == "FULFILLMENT_RETRY")
        ) or 0
        return self.db.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.order_id == order.id, AuditLog.event_type == "FULFILLMENT_FAILED", AuditLog.id > last_retry_id
            )
        ) or 0

    def _notify_input_correction_required(self, order: Order) -> None:
        """Send the customer a correction prompt. Reads input schema from product metadata."""
        try:
            meta = (order.product.product_metadata or {}) if order.product else {}
            supplier_raw = meta.get("supplier_raw") or {}
            inputs_schema: list[dict] = supplier_raw.get("reseller_inputs") or []
            required_fields = [f["name"] for f in inputs_schema if f.get("required", True)]

            if required_fields:
                # Show field names (schema names, not customer values) in the prompt.
                fields_display = " / ".join(required_fields)
                text = (
                    f"❌ Input Correction Required\n\n"
                    f"Order: #{order.internal_order_id}\n"
                    f"Product: {order.product.name if order.product else 'your product'}\n\n"
                    f"The {fields_display} you provided could not be processed by the provider.\n\n"
                    f"Please reply with your corrected {fields_display}:"
                )
            else:
                text = (
                    f"❌ Input Correction Required\n\n"
                    f"Order: #{order.internal_order_id}\n\n"
                    f"Your order requires a correction before the provider can complete it.\n\n"
                    f"Please reply with the required information:"
                )

            self.notifications.notify(order, "INPUT_CORRECTION_REQUIRED", text)
        except Exception:
            # Notification failure must not alter order state.
            logger.warning(
                "fulfillment_correction_notify_failed: order_id=%s",
                order.internal_order_id,
                exc_info=True,
            )

    def resubmit_input(
        self,
        order_id: int,
        corrected_inputs: dict[str, Any],
    ) -> Order:
        """Submit corrected buyer inputs for an order in FULFILLMENT_REVIEW.

        Duplicate protection: acquires a row-level lock on the Order before
        checking awaiting_input_correction. A concurrent request that arrives
        after the first successful resubmit finds the flag False and aborts.

        NEVER creates a new SupplierOrder.
        NEVER reuses the create-order idempotency key.
        """
        from sqlalchemy import select

        if not corrected_inputs:
            raise ValueError("corrected_inputs must be non-empty")

        # Row-level lock — prevents two simultaneous Telegram updates from
        # both submitting a correction.
        order = self.db.scalar(
            select(Order).where(Order.id == order_id).with_for_update()
        )
        if order is None:
            raise ValueError(f"Order {order_id} not found")

        if not order.awaiting_input_correction:
            # Already submitted (or flag was cleared). Idempotent — do nothing.
            logger.info(
                "resubmit_input_skipped: order_id=%s awaiting_correction=False (duplicate or race)",
                order_id,
            )
            return order

        if order.status != OrderStatus.FULFILLMENT_REVIEW.value:
            raise ValueError(
                f"Cannot resubmit input: order {order_id} is in status {order.status}, "
                "expected FULFILLMENT_REVIEW"
            )

        # Load SupplierOrder and resolve provider.
        from sqlalchemy.orm import joinedload
        order = self.db.scalar(
            select(Order)
            .options(
                joinedload(Order.product),
                joinedload(Order.user),
                joinedload(Order.supplier_order),
            )
            .where(Order.id == order_id)
        )
        if order is None:
            raise ValueError(f"Order {order_id} not found on reload")

        supplier_order = order.supplier_order
        if supplier_order is None or not supplier_order.supplier_order_id:
            raise ValueError(
                f"Order {order_id} has no supplier_order_id — cannot resubmit input."
            )

        active_supplier, provider_slug = self._resolve_provider_for_order(supplier_order)

        if not hasattr(active_supplier, "resubmit_order_input"):
            raise ValueError(
                f"Provider '{provider_slug}' does not support input correction. "
                "Cannot resubmit inputs for this order."
            )

        # Claim the correction atomically before the network call.
        # Clears the flag immediately so a concurrent request cannot proceed.
        order.awaiting_input_correction = False
        order.collected_inputs = corrected_inputs  # update authoritative copy
        self.db.add(AuditLog(
            order_id=order.id,
            actor_type="customer",
            actor_id=str(order.user.telegram_user_id if order.user else "unknown"),
            event_type="INPUT_CORRECTION_SUBMITTED",
            from_state=order.status,
            to_state=order.status,
            # NEVER log input values — only record the event
        ))
        self.db.commit()  # persist flag=False before network call

        try:
            result = active_supplier.resubmit_order_input(
                supplier_order.supplier_order_id,
                corrected_inputs,
            )
        except ProviderError as exc:
            # Resubmission failed. Restore the flag so the customer can try again.
            order.awaiting_input_correction = True
            order.failure_reason = (
                f"[INPUT_REJECTED] Correction could not be submitted: {exc.__class__.__name__}."
            )
            self.db.commit()
            log_event(
                logger, "RESUBMIT_INPUT_FAILED",
                order_id=order.internal_order_id,
                provider_slug=provider_slug,
                error_type=exc.__class__.__name__,
            )
            raise

        # Update supplier order and transition to FULFILLMENT_PENDING.
        supplier_order.status = result.status.upper() if result.status else "PENDING"
        supplier_order.supplier_response = {
            **(supplier_order.supplier_response or {}),
            "resubmit_internal_status": result.status,
        }
        self._transition(order, OrderStatus.FULFILLMENT_PENDING, "customer", "INPUT_CORRECTION_ACCEPTED")
        self.db.commit()

        log_event(
            logger, "RESUBMIT_INPUT_OK",
            order_id=order.internal_order_id,
            supplier_order_id=supplier_order.supplier_order_id,
            provider_slug=provider_slug,
        )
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
            # Admin has taken over \u2014 clear correction flag to avoid stale state.
            order.awaiting_input_correction = False
            self.db.commit()
        return self.fulfill_order(order_id)

    def _transition(
        self,
        order: Order,
        target: OrderStatus,
        actor_id: str = "system",
        event_type: str = "STATE_TRANSITION",
    ) -> None:
        if order.status == target.value:
            return
        old = order.status
        validate_transition(old, target)
        order.status = target.value
        self.db.add(AuditLog(order_id=order.id, actor_type="system", actor_id=actor_id, event_type=event_type, from_state=old, to_state=target.value))
        self._sync_giveaway_winner_status(order, target)
        from .purchase_notifications import enqueue_purchase_status_update
        enqueue_purchase_status_update(self.db, order.id, target.value, self.settings)
        if target == OrderStatus.FULFILLED:
            # Phase 6: Purchase Loyalty Ticket Earning
            try:
                if self.settings and self.settings.ticket_earning_enabled:
                    customer_amount = Decimal(str(order.customer_amount or 0))
                    egp_per_ticket = Decimal(str(self.settings.ticket_earning_egp_per_ticket))
                    if egp_per_ticket > 0 and customer_amount > 0:
                        earned_tickets = int(customer_amount // egp_per_ticket)
                        if earned_tickets > 0:
                            from .ticket_service import TicketService

                            TicketService(self.db).earn_tickets(
                                customer_id=order.user_id,
                                amount=earned_tickets,
                                source_type="ORDER_PURCHASE",
                                source_id=str(order.id),
                                description=f"Loyalty tickets for order #{order.internal_order_id}",
                            )
            except Exception:
                logger.warning("Failed to award purchase tickets for fulfilled order %s", order.id, exc_info=True)

            # Phase 6: Fulfillment-Time Referral Loyalty Ticket Settlement
            try:
                from .referral_service import ReferralService

                ReferralService(self.db, self.settings).settle_referral_ticket_reward(order)
            except Exception:
                logger.warning("Failed to settle referral ticket reward for fulfilled order %s", order.id, exc_info=True)

            try:
                from .campaign_service import CampaignService
                CampaignService(self.db, self.settings).process_order_fulfilled(order)
            except Exception:
                logger.warning("Failed to evaluate campaign qualification for fulfilled order %s", order.id, exc_info=True)
        elif target in {OrderStatus.REFUNDED, OrderStatus.CANCELLED}:
            # Phase 6 & Phase 7A: Ticket clawback and monetary refund MUST be atomic.
            # If an order is refunded, ticket clawback runs first (Rank 8).
            if target == OrderStatus.REFUNDED or (target == OrderStatus.CANCELLED and old == OrderStatus.FULFILLED.value):
                from .order_ticket_refund_service import OrderTicketRefundService

                # Do NOT catch/swallow: ticket clawback failure must abort transaction
                OrderTicketRefundService(self.db, self.settings).process_order_refund_clawback(
                    order.id, caller_owns_commit=True
                )

            # Phase 7A: Wallet monetary refund (Rank 9)
            # Do NOT catch/swallow: wallet credit failure must abort transaction
            self._process_wallet_refund_if_eligible(order, target)

            # Restore / void promo code usage if applied (idempotent, caller_owns_commit=True)
            if getattr(order, "promocode_id", None):
                try:
                    from .promocode_service import PromoCodeService
                    PromoCodeService(self.db, self.settings).void_order_usage(
                        order.id, caller_owns_commit=True
                    )
                except Exception:
                    logger.warning("Failed to void promocode usage for order %s", order.id, exc_info=True)

            try:
                from .campaign_service import CampaignService
                # caller_owns_commit=True: participates in the atomic fulfilment pipeline.
                # Order status, ticket clawback, wallet refund, and raffle reversal are
                # all committed or rolled back together by the caller's transaction.
                CampaignService(self.db, self.settings).process_order_voided(
                    order,
                    void_reason=f"ORDER_{target.value}",
                    caller_owns_commit=True,
                )
            except Exception:
                logger.warning("Failed to void campaign tickets for order %s", order.id, exc_info=True)


    def _process_wallet_refund_if_eligible(self, order: Order, target: OrderStatus) -> None:
        """Process monetary refund for eligible subzone_wallet purchases.

        Refund Eligibility Matrix (Revision 4 Section 7):
          1. Payment method is 'subzone_wallet'
          2. Payment status is 'COMPLETED'
          3. Order reaches an eligible terminal failure/refund state (REFUNDED, CANCELLED)
          4. Product was not delivered (delivery_result is None) or administrative refund
          5. Order has not already received an ORDER_REFUND (idempotency guarantee)

        Invariants:
          - Full refund only: credit amount == order.customer_amount exactly.
          - Rank order: Rank 5 Order -> Rank 8 CustomerTicketBalance -> Rank 9 UserWallet.
          - Idempotency key: f"order_refund:{order.id}"
          - Single DB transaction: fails atomic with ticket clawback on any error.
        """
        payment = order.payment
        if payment is None:
            payment = self.db.scalar(select(Payment).where(Payment.order_id == order.id))
            if payment is None:
                return

        if payment.wallet_method != "subzone_wallet":
            return

        if payment.status != "COMPLETED":
            return

        if target not in {OrderStatus.REFUNDED, OrderStatus.CANCELLED}:
            return

        # Check existing refund to prevent duplicate credits (idempotent replay)
        existing_refund = self.db.scalar(
            select(WalletTransaction).where(
                WalletTransaction.reference_type == "order",
                WalletTransaction.reference_id == str(order.id),
                WalletTransaction.type == "ORDER_REFUND",
            )
        )
        if existing_refund is not None:
            return

        refund_amount = order.customer_amount
        if refund_amount <= Decimal("0.00"):
            payment.status = "REFUNDED"
            return

        # Lock UserWallet (Rank 9 FOR UPDATE)
        from .wallet_service import WalletService
        wallet_svc = WalletService(self.db)
        wallet = wallet_svc.get_customer_wallet_for_update(order.user_id, currency="EGP")

        # Credit spendable balance with exact customer_amount
        wallet_svc.credit(
            wallet_id=wallet.id,
            amount=refund_amount,
            type="ORDER_REFUND",
            reference_type="order",
            reference_id=str(order.id),
            idempotency_key=f"order_refund:{order.id}",
            description=f"Refund for order #{order.internal_order_id}",
        )
        payment.status = "REFUNDED"

    def admin_transition_order(
        self,
        order_id: int,
        target: OrderStatus,
        actor_id: str,
        reason: str | None = None,
        failure_reason: str | None = None,
    ) -> Order:
        """Authoritative admin status transition executing domain side-effects.

        Acquires Rank 5 row lock on Order, validates transition, invokes
        authoritative _transition() (triggering wallet refund, ticket clawback,
        and campaign voiding atomically where applicable), and commits.
        """
        with self._lock_for(order_id):
            order = self.db.scalar(
                select(Order)
                .where(Order.id == order_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if order is None:
                raise ValueError("Order not found")

            old_status = order.status
            if old_status == target.value:
                return order

            validate_transition(old_status, target)

            if failure_reason is not None and target == OrderStatus.FAILED:
                order.failure_reason = failure_reason[:1000]

            self._transition(
                order,
                target,
                actor_id=actor_id,
                event_type="ADMIN_STATUS_OVERRIDE",
            )
            if target in {OrderStatus.FAILED, OrderStatus.CANCELLED, OrderStatus.REFUNDED}:
                from .own_stock import release_order_reservations

                release_order_reservations(self.db, order.id)
            self.db.commit()
            self.db.refresh(order)
            return order

    def _sync_giveaway_winner_status(self, order: Order, target: OrderStatus) -> None:
        winner = self.db.scalar(select(GiveawayWinner).where(GiveawayWinner.order_id == order.id))
        if winner is not None:
            old_status = winner.fulfillment_status
            if target == OrderStatus.FULFILLED:
                winner.fulfillment_status = "FULFILLED"
                if old_status != "FULFILLED" and self.settings:
                    from .giveaway_notifications import (
                        GIVEAWAY_EVENT_PRIZE_DELIVERED,
                        enqueue_giveaway_notification,
                    )
                    enqueue_giveaway_notification(
                        self.db,
                        giveaway_id=winner.giveaway_id,
                        notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
                        winner_id=winner.id,
                        order_id=order.id,
                        settings=self.settings,
                    )
            elif target in {OrderStatus.FULFILLMENT_REVIEW, OrderStatus.FAILED}:
                winner.fulfillment_status = "FAILED"
                if old_status != "FAILED" and self.settings:
                    from .giveaway_notifications import (
                        GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED,
                        enqueue_giveaway_notification,
                    )
                    enqueue_giveaway_notification(
                        self.db,
                        giveaway_id=winner.giveaway_id,
                        notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED,
                        winner_id=winner.id,
                        order_id=order.id,
                        settings=self.settings,
                        extra_data={"error": order.failure_reason},
                    )
            elif target in {OrderStatus.FULFILLMENT_PROCESSING, OrderStatus.FULFILLMENT_PENDING}:
                winner.fulfillment_status = "PROCESSING" if target == OrderStatus.FULFILLMENT_PROCESSING else "PENDING"
            winner.updated_at = datetime.now(UTC)

