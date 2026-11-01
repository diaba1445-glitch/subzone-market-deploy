from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..logging_config import log_event
from ..models import AuditLog, Order, Payment, PaymentEvent, PaymentTransaction, WalletDeposit
from ..pricing import money
from ..providers.base import PaymentProvider, ProviderContractError, ProviderError, PaymentStatusResult, normalize_payment_status
from ..security import digest_webhook_payload
from ..state_machine import OrderStatus, validate_transition
from .fulfillment import FulfillmentService
from .notifications import NotificationService
from .purchase_notifications import enqueue_purchase_notification, enqueue_purchase_status_update

logger = logging.getLogger(__name__)


class PaymentWebhookError(ValueError):
    pass


class PaymentService:
    def __init__(self, db: Session, provider: PaymentProvider, settings: Settings, fulfillment: FulfillmentService | None = None, notifications: NotificationService | None = None) -> None:
        self.db = db
        self.provider = provider
        self.settings = settings
        self.fulfillment = fulfillment
        self.notifications = notifications

    def get_payment_status(self, payment_id: int) -> PaymentStatusResult:
        payment = self.db.get(Payment, payment_id)
        if payment is None:
            raise PaymentWebhookError("Payment transaction is not available")
        if payment.gateway_reference:
            return self.provider.get_payment_status(reference=payment.gateway_reference)
        # V1_LEGACY_FALLBACK: payments created before V2 migration may lack gateway_reference.
        # TODO: remove after migration window once all in-flight V1 payments have drained.
        logger.info(
            "payment_poll_legacy_v1_no_reference: payment_id=%s - skipping V2 status poll",
            payment_id,
        )
        raise PaymentWebhookError(
            "Payment has no gateway reference; V2 status polling is unavailable for legacy in-flight payments"
        )

    def create_payment(self, order_id: int, wallet_number: str) -> tuple[Order, Payment, str]:
        from .orders import OrderService

        return OrderService(self.db, self.settings).create_payment_request(order_id, wallet_number, self.provider)

    def confirm_payment(self, payment_id: int) -> PaymentStatusResult:
        payment = self.db.get(Payment, payment_id)
        if payment is None or not payment.gateway_reference:
            raise PaymentWebhookError("Payment reference is not available")
        return self.provider.confirm_payment(reference=payment.gateway_reference)

    def verify_payment(self, payment_id: int) -> bool:
        payment = self.db.get(Payment, payment_id)
        if payment is None or not payment.gateway_reference:
            return False
        status = self.provider.get_payment_status(reference=payment.gateway_reference)
        if money(status.amount) != money(payment.amount):
            raise PaymentWebhookError("Provider amount does not match order amount")
        if payment.gateway_reference and status.reference and payment.gateway_reference != status.reference:
            raise PaymentWebhookError("Provider reference does not match order payment")
        return status.status == "completed"

    def refund_payment(self, payment_id: int, amount: Decimal | None = None) -> None:
        raise ProviderContractError("The supplied payment gateway contract does not document refunds")

    # ---------------------------------------------------------------------------
    # V2/V1 webhook body parsers
    # ---------------------------------------------------------------------------

    # Known event → canonical status (REQ-12-D)
    _EVENT_STATUS_MAP: dict[str, str | None] = {
        "transaction.completed": "completed",
        "transaction.rejected": "rejected",
        "transaction.failed": "failed",
        "transaction.updated": None,  # use data.status
    }
    _TERMINAL_FAILURE_STATUSES = {"rejected", "failed", "cancelled", "expired"}

    @staticmethod
    def _parse_v2_body(payload: dict[str, Any]) -> tuple | None:
        """Return (reference, event_type, claimed_status, tx_id, claimed_amount, gateway_order_id) or None."""
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        reference = str(data.get("reference") or "")
        if not reference:
            return None
        event_type = str(payload.get("event") or "")
        expected_for_event = PaymentService._EVENT_STATUS_MAP.get(event_type)
        data_status = normalize_payment_status(data.get("status"))
        if expected_for_event is not None:
            # Event maps to a known status; validate data.status is consistent.
            claimed_status = expected_for_event
            if data_status and data_status != claimed_status:
                raise PaymentWebhookError(
                    f"Webhook event/status inconsistency: event={event_type!r} data.status={data_status!r}"
                )
        else:
            # transaction.updated or unknown — fall back to data.status
            claimed_status = data_status
        # REQ-1: use data["transaction_id"], NOT data["id"]
        tx_id = str(data.get("transaction_id") or "")
        claimed_amount = data.get("amount")
        gateway_order_id = data.get("order_id") or None
        return reference, event_type, claimed_status, tx_id, claimed_amount, gateway_order_id

    @staticmethod
    def _parse_v1_body(payload: dict[str, Any]) -> tuple | None:
        """Return (tx_id, reference, claimed_status, claimed_amount) or None."""
        transaction = payload.get("transaction")
        if not isinstance(transaction, dict):
            return None
        tx_id = str(transaction.get("id") or "")
        reference = str(transaction.get("reference") or "")
        claimed_status = normalize_payment_status(transaction.get("status"))
        if not tx_id or not claimed_status:
            return None
        return tx_id, reference, claimed_status, transaction.get("amount")

    @staticmethod
    def _build_event_id(headers: dict[str, str], reference: str, event_label: str, is_v2: bool) -> str:
        """Delivery-level idempotency key (REQ-16)."""
        delivery_id = headers.get("x-sha7nawy-delivery", "").strip()
        if is_v2 and delivery_id:
            return f"delivery:{delivery_id}"
        key = reference or headers.get("x-transaction-id", "")
        return f"{key}:{event_label}"

    def process_webhook(self, payload: dict[str, Any], raw_body: bytes, headers: dict[str, str] | None = None) -> dict[str, Any]:
        headers = {key.lower(): value for key, value in (headers or {}).items()}

        # ---- Detect body shape -----------------------------------------
        v2_fields = self._parse_v2_body(payload)
        is_v2 = v2_fields is not None

        if is_v2:
            reference, event_type, claimed_status, tx_id, claimed_amount, gateway_order_id = v2_fields
            if not claimed_status:
                raise PaymentWebhookError("V2 webhook data.status is required")
        else:
            # V1_LEGACY_FALLBACK: support in-flight V1 transactions during migration window.
            # TODO: remove after migration window once all V1 payments have drained.
            v1_fields = self._parse_v1_body(payload)
            if v1_fields is None:
                raise PaymentWebhookError("Webhook payload is missing required transaction fields")
            tx_id, reference, claimed_status, claimed_amount = v1_fields
            event_type = str(payload.get("event") or f"transaction.{claimed_status}")
            gateway_order_id = None

        if not claimed_status:
            raise PaymentWebhookError("Webhook transaction status is required")

        # ---- Idempotency event_id (REQ-16) -----------------------------
        # transaction.updated doesn't imply a status, so include it: a later update with a new status isn't a duplicate.
        label = event_type or claimed_status
        if self._EVENT_STATUS_MAP.get(event_type, "") is None or not event_type:
            label = f"{label}:{claimed_status}"
        event_id = self._build_event_id(headers, reference or tx_id, label, is_v2)

        event = self.db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id).with_for_update())
        if event and event.processed_at:
            # Before late cancelled payments were quarantined, completed events
            # were permanently marked ignored. Re-open that specific legacy case
            # if the gateway retries it after this behavior is deployed.
            reopen_legacy_cancelled_completion = False
            if event.status == "IGNORED_ORDER_CANCELLED" and claimed_status == "completed" and event.payment_id:
                prior_payment = self.db.get(Payment, event.payment_id)
                prior_order = self.db.get(Order, prior_payment.order_id) if prior_payment else None
                reopen_legacy_cancelled_completion = (
                    prior_order is not None and prior_order.status == OrderStatus.CANCELLED.value
                )
            if not reopen_legacy_cancelled_completion:
                return {"ok": True, "duplicate": True, "event_id": event_id}
            event.status = "RECEIVED"
            event.processed_at = None
            event.error = None
        if event is None:
            event = PaymentEvent(
                event_id=event_id,
                event_type=event_type or f"transaction.{claimed_status}",
                status="RECEIVED",
                payload=payload,
                gateway_transaction_id=tx_id or None,
                gateway_reference=reference or None,
            )
            self.db.add(event)
            try:
                self.db.commit()
            except IntegrityError:
                # Concurrent delivery of the same event won the insert.
                self.db.rollback()
                event = self.db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
                if event is None or event.processed_at:
                    return {"ok": True, "duplicate": True, "event_id": event_id}

        # ---- Payment lookup (REQ-13) -----------------------------------
        # Row lock serialises concurrent deliveries so side effects run once.
        if is_v2:
            # V2: reference-only lookup; never fall back to tx_id for V2 webhooks.
            payment = self.db.scalar(select(Payment).where(Payment.gateway_reference == reference).with_for_update())
        else:
            # V1_LEGACY_FALLBACK: try reference first, then tx_id.
            payment = self.db.scalar(
                select(Payment).where(
                    (Payment.gateway_reference == reference) | (Payment.gateway_transaction_id == tx_id)
                ).with_for_update()
            )

        if payment is None:
            if is_v2:
                deposit = self.db.scalar(
                    select(WalletDeposit).where(WalletDeposit.gateway_reference == reference).with_for_update()
                )
            else:
                deposit = self.db.scalar(
                    select(WalletDeposit).where(
                        (WalletDeposit.gateway_reference == reference) | (WalletDeposit.gateway_transaction_id == tx_id)
                    ).with_for_update()
                )
            if deposit is not None:
                return self._process_deposit_webhook(
                    deposit, event, tx_id, reference, claimed_status, claimed_amount, gateway_order_id, payload, is_v2
                )
            event.status = "IGNORED_UNKNOWN_PAYMENT"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            return {"ok": True, "ignored": True, "event_id": event_id}

        event.payment_id = payment.id
        order = self.db.get(Order, payment.order_id, with_for_update=True)
        if order is None:
            raise PaymentWebhookError("Payment order is missing")

        # A concurrent delivery already completed this payment while we waited for the lock.
        if (
            claimed_status == "completed"
            and payment.status == "COMPLETED"
            and order.status != OrderStatus.CANCELLED.value
        ):
            event.status = "PROCESSED_COMPLETED"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            return {"ok": True, "duplicate": True, "event_id": event_id, "order_id": order.internal_order_id}

        # Money arrived for an order that is already terminal: record it, never fulfil.
        if claimed_status == "completed" and order.status in {OrderStatus.FAILED.value, OrderStatus.REFUNDED.value}:
            event.event_type = f"LATE_PAYMENT_ON_{order.status}_ORDER"
            event.status = "QUARANTINED_LATE_PAYMENT"
            event.processed_at = datetime.now(UTC)
            self.db.add(AuditLog(
                order_id=order.id, actor_type="system", actor_id="payment-webhook",
                event_type="LATE_PAYMENT_QUARANTINED", from_state=order.status, to_state=order.status,
                details=f"Late payment received on {order.status} order (event {event_id})",
            ))
            self.db.commit()
            logger.warning("webhook_late_payment_quarantined: order_id=%s status=%s event_id=%s", order.internal_order_id, order.status, event_id)
            return {"ok": True, "ignored": True, "reason": "order_terminal_quarantined", "event_id": event_id}

        if order.status == OrderStatus.CANCELLED.value and claimed_status != "completed":
            event.status = "IGNORED_ORDER_CANCELLED"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            log_event(logger, "WEBHOOK_IGNORED_CANCELLED_ORDER", order_id=order.internal_order_id, event_id=event_id)
            return {"ok": True, "ignored": True, "reason": "order_cancelled", "event_id": event_id}

        try:
            # F. order_id cross-check (REQ-12-F)
            if gateway_order_id and gateway_order_id != order.internal_order_id:
                logger.warning(
                    "webhook_order_id_mismatch: event_id=%s expected=%s received=%s payment_id=%s",
                    event_id, order.internal_order_id, gateway_order_id, payment.id,
                )
                event.status = "FAILED_ORDER_ID_MISMATCH"
                event.processed_at = datetime.now(UTC)
                event.error = f"order_id mismatch: expected={order.internal_order_id!r} got={gateway_order_id!r}"
                self.db.commit()
                raise PaymentWebhookError("Webhook order_id does not match the stored order")

            # Status verification via provider (REQ-12-E)
            verified = None
            if self.settings.payment_gateway_webhook_verify_status:
                verify_ref = reference or payment.gateway_reference
                if verify_ref:
                    # V2: always use reference for status check.
                    verified = self.provider.get_payment_status(reference=verify_ref)
                # V1_LEGACY_FALLBACK: no reference available — skip live verification.

            if verified is not None:
                if normalize_payment_status(verified.status) != claimed_status:
                    raise PaymentWebhookError("Webhook status does not match provider status")
                if claimed_amount is not None and money(Decimal(str(claimed_amount))) != money(payment.amount):
                    raise PaymentWebhookError("Webhook amount does not match order amount")
                if money(verified.amount) != money(payment.amount):
                    raise PaymentWebhookError("Provider amount does not match order amount")
                if verified.reference and payment.gateway_reference and verified.reference != payment.gateway_reference:
                    raise PaymentWebhookError("Provider reference does not match order payment")
            else:
                # E. Amount check without live verification (REQ-12-E)
                if claimed_amount is not None and money(Decimal(str(claimed_amount))) != money(payment.amount):
                    raise PaymentWebhookError("Webhook amount does not match order amount")

            # A local cancellation cannot revoke a transfer already started with
            # Sha7nawy. Verify the late completion, record the funds, and require
            # an operator to resolve it. Never fulfil a cancelled order.
            if order.status == OrderStatus.CANCELLED.value and claimed_status == "completed":
                if verified is None and claimed_amount is None:
                    raise PaymentWebhookError(
                        "Late completed webhook is missing amount while live status verification is disabled"
                    )
                payment.status = "COMPLETED"
                payment.provider_status = "completed_after_cancelled"
                if tx_id:
                    payment.gateway_transaction_id = payment.gateway_transaction_id or tx_id
                payment.raw_response = payload

                if self.db.scalar(select(PaymentTransaction).where(PaymentTransaction.payment_id == payment.id)) is None:
                    self.db.add(PaymentTransaction(
                        order_id=order.id,
                        payment_id=payment.id,
                        amount=payment.amount,
                        payment_fee=order.payment_fee,
                        currency=order.currency,
                        status="COMPLETED",
                        gateway_transaction_id=payment.gateway_transaction_id,
                    ))

                event.event_type = "LATE_PAYMENT_ON_CANCELLED_ORDER"
                event.status = "QUARANTINED_LATE_PAYMENT"
                event.processed_at = datetime.now(UTC)
                self.db.add(AuditLog(
                    order_id=order.id,
                    actor_type="system",
                    actor_id="payment-webhook",
                    event_type="LATE_PAYMENT_QUARANTINED",
                    from_state=order.status,
                    to_state=order.status,
                    details=(
                        f"Verified Sha7nawy payment received after local cancellation "
                        f"(reference={reference}, transaction_id={tx_id or 'unknown'}, "
                        f"amount={claimed_amount if claimed_amount is not None else payment.amount})"
                    ),
                ))
                self.db.commit()
                logger.critical(
                    "sha7nawy_late_payment_quarantined: order_id=%s payment_id=%s event_id=%s reference=%s",
                    order.internal_order_id,
                    payment.id,
                    event_id,
                    reference,
                )
                self._alert_late_cancelled_payment(order, payment, event_id)
                return {
                    "ok": True,
                    "ignored": True,
                    "quarantined": True,
                    "reason": "order_cancelled",
                    "event_id": event_id,
                    "order_id": order.internal_order_id,
                }

            if claimed_status == "completed":
                payment.status = "COMPLETED"
                payment.provider_status = claimed_status
                if tx_id:
                    payment.gateway_transaction_id = payment.gateway_transaction_id or tx_id
                if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value}:
                    self._transition(order, OrderStatus.PAYMENT_CONFIRMED, "payment-webhook", "PAYMENT_CONFIRMED")
                    order.payment_confirmed_at = datetime.now(UTC)
                elif order.status == OrderStatus.PAYMENT_CONFIRMED.value:
                    order.payment_confirmed_at = order.payment_confirmed_at or datetime.now(UTC)
                if order.status == OrderStatus.PAYMENT_CONFIRMED.value:
                    self._transition(order, OrderStatus.FULFILLMENT_PENDING, "payment-webhook", "FULFILLMENT_PENDING")
                if self.db.scalar(select(PaymentTransaction).where(PaymentTransaction.payment_id == payment.id)) is None:
                    self.db.add(PaymentTransaction(order_id=order.id, payment_id=payment.id, amount=payment.amount, payment_fee=order.payment_fee, currency=order.currency, status="COMPLETED", gateway_transaction_id=payment.gateway_transaction_id))
                event.status = "PROCESSED_COMPLETED"
                log_event(logger, "PAYMENT_CONFIRMED", order_id=order.internal_order_id, payment_id=payment.gateway_transaction_id, telegram_user_id=order.user.telegram_user_id)
                if self.notifications:
                    self.notifications.notify(order, "PAYMENT_CONFIRMED", f"Payment confirmed\n\nOrder: {order.internal_order_id}\nPreparing your product...")
                enqueue_purchase_notification(self.db, order.id, self.settings)
                try:
                    from .referral_service import ReferralService
                    ReferralService(self.db, self.settings).handle_order_completed(order)
                except Exception:
                    logger.warning("Failed to evaluate referral conversion for order %s", order.id, exc_info=True)
                if getattr(order, "promocode_id", None):
                    try:
                        from .promocode_service import PromoCodeService
                        PromoCodeService(self.db, self.settings).record_usage(
                            promocode_id=order.promocode_id, user_id=order.user_id,
                            order_id=order.id, discount_amount=order.discount_amount,
                        )
                    except Exception:
                        logger.warning("Failed to record promocode usage for order %s", order.id, exc_info=True)
            elif claimed_status in self._TERMINAL_FAILURE_STATUSES:
                payment.status = "FAILED"
                payment.provider_status = claimed_status
                if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value}:
                    self._transition(order, OrderStatus.FAILED, "payment-webhook", "PAYMENT_FAILED")
                    order.failure_reason = "Payment was rejected by the gateway"
                    from .own_stock import release_order_reservations
                    release_order_reservations(self.db, order.id)
                event.status = "PROCESSED_FAILED"
                if self.notifications:
                    self.notifications.notify(order, "PAYMENT_FAILED", f"Payment failed\n\nOrder: {order.internal_order_id}\nPlease try again from the Store.")
            else:
                event.status = "RECEIVED_UNSUPPORTED_STATUS"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
        except Exception as exc:
            event.status = "FAILED"
            event.error = str(exc)[:1000]
            self.db.commit()
            raise
        if claimed_status == "completed" and self.fulfillment:
            self.fulfillment.fulfill_order(order.id)
        return {"ok": True, "duplicate": False, "event_id": event_id, "order_id": order.internal_order_id}

    def _alert_late_cancelled_payment(self, order: Order, payment: Payment, event_id: str) -> None:
        """Notify configured admins after a verified payment arrives after cancellation."""
        admin_ids = getattr(self.settings, "admin_telegram_ids", None) or []
        sender = getattr(self.notifications, "sender", None) if self.notifications else None
        if not admin_ids or sender is None:
            logger.critical(
                "sha7nawy_late_payment_admin_alert_unavailable: order_id=%s event_id=%s",
                order.internal_order_id,
                event_id,
            )
            return

        text = (
            "⚠️ <b>Late Sha7nawy Payment Quarantined</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Order: <code>{order.internal_order_id}</code>\n"
            "Order status: <b>CANCELLED</b>\n"
            f"Amount: <code>{payment.amount} {payment.currency}</code>\n"
            f"Reference: <code>{payment.gateway_reference or 'unknown'}</code>\n\n"
            "The payment was verified and recorded. No fulfilment was started. "
            "Please review the order and contact the customer about resolution or refund."
        )
        for admin_id in admin_ids:
            try:
                sender.send_message(int(admin_id), text)
            except Exception:
                logger.exception(
                    "sha7nawy_late_payment_admin_alert_failed: order_id=%s admin_id=%s event_id=%s",
                    order.internal_order_id,
                    admin_id,
                    event_id,
                )

    def _process_deposit_webhook(
        self,
        deposit: WalletDeposit,
        event: PaymentEvent,
        tx_id: str,
        reference: str,
        claimed_status: str,
        claimed_amount: Any,
        gateway_order_id: str | None,
        payload: dict[str, Any],
        is_v2: bool,
    ) -> dict[str, Any]:
        from .deposit_service import DepositService

        event_id = event.event_id
        if deposit.status == "COMPLETED":
            event.status = "PROCESSED_COMPLETED"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            return {"ok": True, "duplicate": True, "event_id": event_id, "deposit_id": deposit.internal_deposit_id}

        if deposit.status == "CANCELLED":
            event.status = "IGNORED_DEPOSIT_CANCELLED"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            return {"ok": True, "ignored": True, "reason": "deposit_cancelled", "event_id": event_id}

        try:
            # F. order_id cross-check for deposits (REQ-12-F)
            if gateway_order_id and gateway_order_id != deposit.internal_deposit_id:
                logger.warning(
                    "webhook_deposit_order_id_mismatch: event_id=%s expected=%s received=%s",
                    event_id, deposit.internal_deposit_id, gateway_order_id,
                )
                event.status = "FAILED_ORDER_ID_MISMATCH"
                event.processed_at = datetime.now(UTC)
                event.error = f"order_id mismatch: expected={deposit.internal_deposit_id!r} got={gateway_order_id!r}"
                self.db.commit()
                raise PaymentWebhookError("Webhook order_id does not match the stored deposit")

            # Status verification via provider (REQ-12-E)
            verified = None
            if self.settings.payment_gateway_webhook_verify_status:
                verify_ref = reference or deposit.gateway_reference
                if verify_ref:
                    # V2: always use reference for status check.
                    verified = self.provider.get_payment_status(reference=verify_ref)
                # V1_LEGACY_FALLBACK: no reference — skip live verification.
            if verified is not None:
                # BUG-07: aliases like "success" are normalized by the provider and the webhook parser.
                if normalize_payment_status(verified.status) != normalize_payment_status(claimed_status):
                    raise PaymentWebhookError("Webhook status does not match provider status")
                if money(verified.amount) != money(deposit.amount):
                    raise PaymentWebhookError("Provider amount does not match deposit amount")
                if verified.reference and deposit.gateway_reference and verified.reference != deposit.gateway_reference:
                    raise PaymentWebhookError("Provider reference does not match deposit payment")

            if claimed_amount is not None and money(Decimal(str(claimed_amount))) != money(deposit.amount):
                raise PaymentWebhookError("Webhook amount does not match deposit amount")

            if claimed_status == "completed":
                deposit_svc = DepositService(self.db, self.settings, self.notifications)
                deposit_svc.complete_deposit(deposit, claimed_amount=deposit.amount, event=event)
                deposit.provider_status = claimed_status
                deposit.raw_response = payload
                event.status = "PROCESSED_COMPLETED"
                event.processed_at = datetime.now(UTC)
                self.db.commit()
                return {"ok": True, "duplicate": False, "event_id": event_id, "deposit_id": deposit.internal_deposit_id}
            elif claimed_status in self._TERMINAL_FAILURE_STATUSES:
                deposit.status = "FAILED"
                deposit.provider_status = claimed_status
                deposit.failure_reason = "Payment rejected by gateway"
                deposit.updated_at = datetime.now(UTC)
                event.status = "PROCESSED_FAILED"
                event.processed_at = datetime.now(UTC)
                self.db.commit()
                if self.notifications and deposit.customer and deposit.customer.telegram_user_id:
                    try:
                        msg = (
                            f"\u26a0\ufe0f <b>\u0644\u0645 \u064a\u062a\u0645 \u062a\u0623\u0643\u064a\u062f \u0627\u0644\u0625\u064a\u062f\u0627\u0639 | Deposit Not Confirmed</b>\n"
                            f"\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
                            f"\ud83d\udcb8 <b>\u0627\u0644\u0645\u0628\u0644\u063a:</b> <code>{deposit.amount:.2f} EGP</code>\n\n"
                            f"\u0644\u0645 \u064a\u062a\u0645 \u062e\u0635\u0645 \u0623\u064a \u0645\u0628\u0644\u063a \u0645\u0646 \u0645\u062d\u0641\u0638\u062a\u0643.\n"
                            f"\u064a\u0631\u062c\u0649 \u0627\u0644\u0645\u062d\u0627\u0648\u0644\u0629 \u0645\u0631\u0629 \u0623\u062e\u0631\u0649."
                        )
                        self.notifications.notify_deposit(
                            telegram_user_id=deposit.customer.telegram_user_id,
                            idempotency_key=f"deposit:{deposit.internal_deposit_id}:FAILED",
                            notification_type="DEPOSIT_FAILED",
                            text=msg,
                        )
                    except Exception:
                        pass
                return {"ok": True, "duplicate": False, "event_id": event_id, "deposit_id": deposit.internal_deposit_id}
            else:
                event.status = "RECEIVED_UNSUPPORTED_STATUS"
                event.processed_at = datetime.now(UTC)
                self.db.commit()
                return {"ok": True, "unsupported": True, "event_id": event_id}
        except Exception as exc:
            event.status = "FAILED"
            event.error = str(exc)[:1000]
            self.db.commit()
            raise

    def _transition(self, order: Order, target: OrderStatus, actor_id: str, event_type: str) -> None:
        if order.status == target.value:
            return
        old = order.status
        validate_transition(old, target)
        order.status = target.value
        self.db.add(AuditLog(order_id=order.id, actor_type="system", actor_id=actor_id, event_type=event_type, from_state=old, to_state=target.value))
        enqueue_purchase_status_update(self.db, order.id, target.value, self.settings)
