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
from ..providers.base import PaymentProvider, ProviderContractError, ProviderError, PaymentStatusResult
from ..security import digest_webhook_payload
from ..state_machine import OrderStatus, validate_transition
from .fulfillment import FulfillmentService
from .notifications import NotificationService
from .purchase_notifications import enqueue_purchase_notification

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
        if payment is None or not payment.gateway_transaction_id:
            raise PaymentWebhookError("Payment transaction is not available")
        return self.provider.get_payment_status(transaction_id=payment.gateway_transaction_id)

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
        if payment is None or not payment.gateway_transaction_id:
            return False
        status = self.get_payment_status(payment_id)
        if money(status.amount) != money(payment.amount):
            raise PaymentWebhookError("Provider amount does not match order amount")
        if payment.gateway_reference and status.reference and payment.gateway_reference != status.reference:
            raise PaymentWebhookError("Provider reference does not match order payment")
        return status.status == "completed"

    def refund_payment(self, payment_id: int, amount: Decimal | None = None) -> None:
        raise ProviderContractError("The supplied payment gateway contract does not document refunds")

    def process_webhook(self, payload: dict[str, Any], raw_body: bytes, headers: dict[str, str] | None = None) -> dict[str, Any]:
        headers = {key.lower(): value for key, value in (headers or {}).items()}
        transaction = payload.get("transaction")
        if not isinstance(transaction, dict):
            raise PaymentWebhookError("Webhook transaction object is required")
        tx_id = str(transaction.get("id") or headers.get("x-transaction-id") or "")
        reference = str(transaction.get("reference") or headers.get("x-transaction-reference") or "")
        claimed_status = str(transaction.get("status") or headers.get("x-transaction-status") or "").lower()
        if not tx_id or not claimed_status:
            raise PaymentWebhookError("Webhook transaction id/status is required")
        event_id = f"{tx_id}:{claimed_status}"
        event = self.db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
        if event and event.processed_at:
            return {"ok": True, "duplicate": True, "event_id": event_id}
        if event is None:
            event = PaymentEvent(event_id=event_id, event_type=str(payload.get("event") or "transaction.updated"), status="RECEIVED", payload=payload, gateway_transaction_id=tx_id, gateway_reference=reference or None)
            self.db.add(event)
            self.db.commit()
        payment = self.db.scalar(select(Payment).where((Payment.gateway_transaction_id == tx_id) | (Payment.gateway_reference == reference)))
        if payment is None:
            deposit = self.db.scalar(
                select(WalletDeposit)
                .where((WalletDeposit.gateway_transaction_id == tx_id) | (WalletDeposit.gateway_reference == reference))
                .with_for_update()
            )
            if deposit is not None:
                return self._process_deposit_webhook(deposit, event, tx_id, reference, claimed_status, transaction, payload)
            event.status = "IGNORED_UNKNOWN_PAYMENT"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            return {"ok": True, "ignored": True, "event_id": event_id}
        event.payment_id = payment.id
        order = self.db.get(Order, payment.order_id)
        if order is None:
            raise PaymentWebhookError("Payment order is missing")
        if order.status == OrderStatus.CANCELLED.value:
            event.status = "IGNORED_ORDER_CANCELLED"
            event.processed_at = datetime.now(UTC)
            self.db.commit()
            log_event(logger, "WEBHOOK_IGNORED_CANCELLED_ORDER", order_id=order.internal_order_id, event_id=event_id)
            return {"ok": True, "ignored": True, "reason": "order_cancelled", "event_id": event_id}
        try:
            verified = self.provider.get_payment_status(transaction_id=tx_id) if self.settings.payment_gateway_webhook_verify_status else None
            if verified is not None:
                if verified.status != claimed_status:
                    raise PaymentWebhookError("Webhook status does not match provider status")
                if money(verified.amount) != money(payment.amount):
                    raise PaymentWebhookError("Provider amount does not match order amount")
                if verified.reference and payment.gateway_reference and verified.reference != payment.gateway_reference:
                    raise PaymentWebhookError("Provider reference does not match order payment")
            body_amount = transaction.get("amount")
            if body_amount is not None and money(Decimal(str(body_amount))) != money(payment.amount):
                raise PaymentWebhookError("Webhook amount does not match order amount")
            if claimed_status == "completed":
                payment.status = "COMPLETED"
                payment.provider_status = claimed_status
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
                    self.notifications.notify(order, "PAYMENT_CONFIRMED", f"✅ Payment confirmed\n\nOrder: {order.internal_order_id}\n⏳ Preparing your product...")
                # Enqueue purchase notification into the same financial transaction.
                # Uses a SAVEPOINT internally; never calls Telegram; does not commit.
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
                            promocode_id=order.promocode_id,
                            user_id=order.user_id,
                            order_id=order.id,
                            discount_amount=order.discount_amount,
                        )
                    except Exception:
                        logger.warning("Failed to record promocode usage for order %s", order.id, exc_info=True)
            elif claimed_status in {"rejected", "failed", "cancelled"}:
                payment.status = "FAILED"
                payment.provider_status = claimed_status
                if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value}:
                    self._transition(order, OrderStatus.FAILED, "payment-webhook", "PAYMENT_FAILED")
                    order.failure_reason = "Payment was rejected by the gateway"
                event.status = "PROCESSED_FAILED"
                if self.notifications:
                    self.notifications.notify(order, "PAYMENT_FAILED", f"❌ Payment failed\n\nOrder: {order.internal_order_id}\nPlease try again from the Store.")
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

    def _process_deposit_webhook(
        self,
        deposit: WalletDeposit,
        event: PaymentEvent,
        tx_id: str,
        reference: str,
        claimed_status: str,
        transaction: dict[str, Any],
        payload: dict[str, Any],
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
            verified = (
                self.provider.get_payment_status(transaction_id=tx_id)
                if self.settings.payment_gateway_webhook_verify_status
                else None
            )
            if verified is not None:
                # BUG-07: Normalize both sides of the status comparison so that
                # gateway aliases like "success" don't cause a false mismatch.
                _COMPLETED_ALIASES = {"completed", "success", "paid", "captured"}
                verified_norm = "completed" if verified.status.lower() in _COMPLETED_ALIASES else verified.status.lower()
                claimed_norm = "completed" if claimed_status.lower() in _COMPLETED_ALIASES else claimed_status.lower()
                if verified_norm != claimed_norm:
                    raise PaymentWebhookError("Webhook status does not match provider status")
                if money(verified.amount) != money(deposit.amount):
                    raise PaymentWebhookError("Provider amount does not match deposit amount")
                if verified.reference and deposit.gateway_reference and verified.reference != deposit.gateway_reference:
                    raise PaymentWebhookError("Provider reference does not match deposit payment")

            body_amount = transaction.get("amount")
            if body_amount is not None and money(Decimal(str(body_amount))) != money(deposit.amount):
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
            elif claimed_status in {"rejected", "failed", "cancelled"}:
                deposit.status = "FAILED"
                deposit.provider_status = claimed_status
                deposit.failure_reason = "Payment rejected by gateway"
                deposit.updated_at = datetime.now(UTC)
                event.status = "PROCESSED_FAILED"
                event.processed_at = datetime.now(UTC)
                self.db.commit()
                if self.notifications and self.notifications.sender and deposit.customer and deposit.customer.telegram_user_id:
                    try:
                        self.notifications.sender.send_message(
                            deposit.customer.telegram_user_id,
                            f"❌ <b>فشلت عملية الإيداع | Deposit Failed</b>\n\n"
                            f"المبلغ: {deposit.amount:.2f} EGP\n"
                            f"سبب الفشل: تم رفض عملية الدفع من قبل بوابة الدفع أو المحفظة."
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
