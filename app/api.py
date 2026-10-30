from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from .config import get_settings
from .db import get_db
from .models import (
    AuditLog,
    Category,
    Order,
    Payment,
    PaymentEvent,
    PaymentTransaction,
    PricingRule,
    Product,
    Provider,
    RefundTransaction,
    SupplierOrder,
    WalletDeposit,
)
from .pricing import money
from .state_machine import OrderStatus
from .services.purchase_notifications import enqueue_purchase_notification
from .providers.insightx import InsightXProvider
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .providers.registry import get_supplier_provider
from .schemas import (
    CatalogChangeActionRequest,
    CatalogChangeResponse,
    OrderResponse,
    ProductActiveUpdate,
    ProductAdminUpdate,
    ProductPriceUpdate,
    ProductResponse,
)
from .security import admin_api_guard, verify_hmac_signature
from .services.catalog import CatalogService
from .services.catalog_approval_service import CatalogApprovalService
from .services.fulfillment import FulfillmentService
from .services.notifications import NotificationService
from .services.payments import PaymentService, PaymentWebhookError

logger = logging.getLogger(__name__)
router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin_api_guard)])


def _providers():
    settings = get_settings()
    # Note: InsightXProvider returned here is used ONLY for the payment webhook
    # supplier field (kept for backward compatibility with PaymentService signature).
    # Fulfillment routing is now self-resolving via FulfillmentService(supplier=None).
    return settings, Sha7nawyPaymentProvider(settings), InsightXProvider(settings)


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    schema_ok = False
    if db_ok:
        try:
            db.execute(text("SELECT 1 FROM products LIMIT 1"))
            schema_ok = True
        except Exception:
            schema_ok = False
    return {
        "status": "ok" if db_ok and schema_ok else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": db_ok,
        "schema": schema_ok,
        "integrations": {
            "telegram_configured": bool(settings.telegram_bot_token),
            "payment_configured": settings.payment_is_configured(),
            "supplier_configured": settings.supplier_is_configured(),
            "reseller_configured": settings.reseller_is_configured(),
            "prodseller_configured": settings.prodseller_is_configured(),
        },

        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/api/catalog", response_model=list[ProductResponse])
def catalog(db: Session = Depends(get_db)) -> list[ProductResponse]:
    settings = get_settings()
    try:
        return CatalogService(db, settings=settings).list_products()
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database migrations are required") from exc


_MAX_WEBHOOK_BODY_BYTES = 256 * 1024


def _payment_webhook(request: Request, db: Session) -> dict:
    settings, payment_provider, supplier = _providers()
    raw = request.state.raw_body if hasattr(request.state, "raw_body") else None
    if raw is None:
        raise HTTPException(status_code=400, detail="Webhook body was not loaded")
    signature = request.headers.get("x-sha7nawy-signature-256")
    # V2: HMAC is always signed with the Secret Key.
    # Do NOT silently fall back to payment_gateway_webhook_secret for V2.
    if signature is not None:
        if not settings.payment_gateway_secret_key:
            logger.error("webhook_hmac_misconfiguration: x-sha7nawy-signature-256 present but payment_gateway_secret_key is not set")
            raise HTTPException(status_code=401, detail="Webhook HMAC configuration error")
        if not verify_hmac_signature(raw, signature, settings.payment_gateway_secret_key):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
    elif settings.payment_gateway_secret_key:
        # Signature header is absent but secret key is configured — reject.
        logger.warning("webhook_missing_signature: x-sha7nawy-signature-256 header absent but secret key is configured")
        raise HTTPException(status_code=401, detail="Missing webhook signature")
    else:
        # No secret and no signature: nothing to verify against, so fail closed.
        logger.error("webhook_unverifiable: payment_gateway_secret_key is not set")
        raise HTTPException(status_code=503, detail="Webhook verification is not configured")
    # Parse only after the signature is verified so unauthenticated callers can't make us decode JSON.
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook body") from exc
    try:
        sender = None
        if settings.telegram_bot_token:
            from .telegram import TelegramClient

            sender = TelegramClient(settings)
        notifications = NotificationService(db, sender)
        # Phase 3: FulfillmentService is self-resolving -- no injected InsightXProvider.
        # Each order's SupplierOrder.provider_id determines which provider is used.
        fulfillment = FulfillmentService(db, settings=settings, notifications=notifications)
        service = PaymentService(db, payment_provider, settings, fulfillment, notifications)
        return service.process_webhook(payload, raw, dict(request.headers))
    except PaymentWebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("payment_webhook_failed")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Payment processing temporarily unavailable") from exc


@router.post("/webhooks/payment")
@router.post("/api/webhooks/payment")
async def payment_webhook(request: Request, db: Session = Depends(get_db)) -> dict:
    raw = await request.body()
    if len(raw) > _MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Webhook body too large")
    request.state.raw_body = raw
    return _payment_webhook(request, db)


def _process_cryptobot_order(
    db: Session,
    settings: Any,
    order: Order,
    event: PaymentEvent,
    claimed_amount: Decimal,
    invoice_data: dict[str, Any],
) -> dict:
    event_id = event.event_id
    if order.user_id is None:
        logger.error("cryptobot_order_missing_owner: order_id=%s", order.internal_order_id)
        event.status = "FAILED_INVALID_OWNER"
        db.commit()
        raise HTTPException(status_code=400, detail="Order has no owner")

    payment = order.payment
    if payment is None or payment.wallet_method != "cryptobot":
        event.status = "IGNORED_METHOD_MISMATCH"
        db.commit()
        return {"ok": True, "ignored": True, "reason": "method_mismatch"}

    invoice_id = invoice_data.get("invoice_id")
    if not payment.gateway_reference or str(payment.gateway_reference) != str(invoice_id):
        logger.warning(
            "cryptobot_order_invoice_mismatch: order_id=%s expected_inv=%s got_inv=%s",
            order.internal_order_id, payment.gateway_reference, invoice_id,
        )
        event.status = "FAILED_INVOICE_MISMATCH"
        db.commit()
        raise HTTPException(status_code=400, detail="Invoice ID mismatch for order")

    event.payment_id = payment.id

    if order.status in {OrderStatus.CANCELLED.value, OrderStatus.FAILED.value, OrderStatus.REFUNDED.value}:
        event.event_type = f"LATE_PAYMENT_ON_{order.status}_ORDER"
        event.status = "QUARANTINED_LATE_PAYMENT"
        payment.status = "FAILED"
        payment.provider_status = f"paid_after_{order.status.lower()}"
        event.processed_at = datetime.now(UTC)
        db.add(AuditLog(
            order_id=order.id,
            actor_type="cryptobot_webhook",
            actor_id="cryptobot",
            event_type="LATE_PAYMENT_QUARANTINED",
            from_state=order.status,
            to_state=order.status,
            details=f"Late payment of {claimed_amount} USDT received on {order.status} order (invoice {invoice_id})",
        ))
        db.commit()
        logger.warning(
            "cryptobot_webhook_order_terminal_quarantined: order_id=%s status=%s payment_id=%s claimed_amount=%s",
            order.internal_order_id, order.status, payment.id, claimed_amount,
        )
        if getattr(settings, "telegram_bot_token", None) and getattr(settings, "admin_telegram_ids", None):
            try:
                from .telegram import TelegramClient
                client = TelegramClient(settings)
                alert_text = (
                    f"⚠️ <b>Late CryptoBot Payment Quarantined</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Order: <code>{order.internal_order_id}</code>\n"
                    f"Order Status: <b>{order.status}</b>\n"
                    f"Amount: <code>{claimed_amount} USDT</code>\n"
                    f"Invoice ID: <code>{invoice_id}</code>\n\n"
                    f"<i>Payment quarantined without supplier fulfillment. Please review in admin panel.</i>"
                )
                for admin_id in settings.admin_telegram_ids:
                    try:
                        client.send_message(admin_id, alert_text)
                    except Exception:
                        pass
            except Exception:
                pass
        return {"ok": True, "ignored": True, "reason": "order_terminal_quarantined", "event_id": event_id}

    if order.status in {
        OrderStatus.PAYMENT_CONFIRMED.value,
        OrderStatus.FULFILLMENT_PENDING.value,
        OrderStatus.FULFILLMENT_PROCESSING.value,
        OrderStatus.FULFILLED.value,
    }:
        event.status = "PROCESSED_COMPLETED"
        event.processed_at = datetime.now(UTC)
        db.commit()
        return {"ok": True, "duplicate": True, "order_id": order.internal_order_id}

    expected_crypto = payment.crypto_amount
    # A missing expected amount must fail closed, otherwise any paid amount would be accepted.
    if expected_crypto is None or claimed_amount.quantize(Decimal("0.01")) != expected_crypto.quantize(Decimal("0.01")):
        logger.warning(
            "cryptobot_amount_mismatch: order_id=%s expected=%s got=%s",
            order.internal_order_id, expected_crypto, claimed_amount,
        )
        payment.status = "FAILED"
        payment.provider_status = "failed_amount_mismatch"
        event.status = "FAILED_AMOUNT_MISMATCH"
        event.error = f"Crypto amount mismatch: expected={expected_crypto} got={claimed_amount}"
        # Do not set event.processed_at to avoid poisoning idempotency ledger against recovery
        db.commit()
        raise HTTPException(status_code=400, detail="Crypto amount mismatch")

    now = datetime.now(UTC)
    payment.status = "COMPLETED"
    payment.provider_status = "paid"
    payment.raw_response = invoice_data

    if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PAYMENT_PENDING.value, OrderStatus.PENDING_PAYMENT.value}:
        old_status = order.status
        order.status = OrderStatus.PAYMENT_CONFIRMED.value
        order.payment_confirmed_at = now
        db.add(AuditLog(order_id=order.id, actor_type="cryptobot_webhook", actor_id="cryptobot", event_type="PAYMENT_CONFIRMED", from_state=old_status, to_state=order.status))

    if order.status == OrderStatus.PAYMENT_CONFIRMED.value:
        old_status = order.status
        order.status = OrderStatus.FULFILLMENT_PENDING.value
        db.add(AuditLog(order_id=order.id, actor_type="cryptobot_webhook", actor_id="cryptobot", event_type="FULFILLMENT_PENDING", from_state=old_status, to_state=order.status))

    if db.scalar(select(PaymentTransaction).where(PaymentTransaction.payment_id == payment.id)) is None:
        db.add(PaymentTransaction(
            order_id=order.id,
            payment_id=payment.id,
            amount=payment.amount,
            payment_fee=order.payment_fee,
            currency=order.currency,
            status="COMPLETED",
            gateway_transaction_id=payment.gateway_transaction_id,
        ))

    event.event_type = "PAID"
    event.status = "PROCESSED_COMPLETED"
    event.processed_at = now
    db.commit()

    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient
        sender = TelegramClient(settings)
    notifications = NotificationService(db, sender)
    notifications.notify(order, "PAYMENT_CONFIRMED", f"Payment confirmed via CryptoBot (USDT)\n\nOrder: {order.internal_order_id}\nPreparing your product...")

    if order.fulfillment_source == "OWN_STOCK":
        from .services.fulfillment import FulfillmentService

        try:
            FulfillmentService(db, settings=settings, notifications=notifications).fulfill_order(order.id)
        except Exception:
            logger.exception("own_stock_cryptobot_fulfillment_deferred order_id=%s", order.internal_order_id)
            db.rollback()

    enqueue_purchase_notification(db, order.id, settings)

    try:
        from .services.referral_service import ReferralService
        ReferralService(db, settings).handle_order_completed(order)
    except Exception:
        logger.warning("Failed to evaluate referral conversion for order %s", order.id, exc_info=True)

    if getattr(order, "promocode_id", None):
        try:
            from .services.promocode_service import PromoCodeService
            PromoCodeService(db, settings).record_usage(
                promocode_id=order.promocode_id, user_id=order.user_id,
                order_id=order.id, discount_amount=order.discount_amount,
            )
        except Exception:
            logger.warning("Failed to record promocode usage for order %s", order.id, exc_info=True)

    return {"ok": True, "duplicate": False, "event_id": event_id, "order_id": order.internal_order_id}


def _process_cryptobot_deposit(
    db: Session,
    settings: Any,
    deposit: WalletDeposit,
    event: PaymentEvent,
    claimed_amount: Decimal,
    invoice_data: dict[str, Any],
) -> dict:
    from .services.deposit_service import DepositService

    event_id = event.event_id
    if deposit.customer_id is None or deposit.wallet_id is None:
        logger.error("cryptobot_deposit_missing_owner: deposit_id=%s", deposit.internal_deposit_id)
        event.status = "FAILED_INVALID_OWNER"
        db.commit()
        raise HTTPException(status_code=400, detail="Deposit has no owner")

    if deposit.wallet is None or deposit.wallet.customer_id != deposit.customer_id:
        logger.error("cryptobot_deposit_owner_mismatch: deposit=%s cust=%s", deposit.internal_deposit_id, deposit.customer_id)
        event.status = "FAILED_OWNER_MISMATCH"
        db.commit()
        raise HTTPException(status_code=400, detail="Deposit wallet owner mismatch")

    if deposit.wallet_method != "cryptobot":
        event.status = "IGNORED_METHOD_MISMATCH"
        db.commit()
        return {"ok": True, "ignored": True, "reason": "method_mismatch"}

    invoice_id = invoice_data.get("invoice_id")
    if not deposit.gateway_reference or str(deposit.gateway_reference) != str(invoice_id):
        logger.warning(
            "cryptobot_deposit_invoice_mismatch: deposit_id=%s expected_inv=%s got_inv=%s",
            deposit.internal_deposit_id, deposit.gateway_reference, invoice_id,
        )
        event.status = "FAILED_INVOICE_MISMATCH"
        db.commit()
        raise HTTPException(status_code=400, detail="Invoice ID mismatch for deposit")

    if deposit.status == "COMPLETED":
        event.status = "PROCESSED_COMPLETED"
        event.processed_at = datetime.now(UTC)
        db.commit()
        return {"ok": True, "duplicate": True, "event_id": event_id, "deposit_id": deposit.internal_deposit_id}

    if deposit.status in {"CANCELLED", "FAILED"}:
        event.event_type = "LATE_DEPOSIT_ON_CANCELLED"
        event.status = "QUARANTINED_LATE_DEPOSIT"
        deposit.provider_status = f"paid_after_{deposit.status.lower()}"
        event.processed_at = datetime.now(UTC)
        db.commit()
        logger.warning(
            "cryptobot_webhook_deposit_terminal: deposit_id=%s status=%s claimed_amount=%s",
            deposit.internal_deposit_id, deposit.status, claimed_amount,
        )
        if getattr(settings, "telegram_bot_token", None) and getattr(settings, "admin_telegram_ids", None):
            try:
                from .telegram import TelegramClient
                client = TelegramClient(settings)
                alert_text = (
                    f"⚠️ <b>Late CryptoBot Deposit Quarantined</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Deposit: <code>{deposit.internal_deposit_id}</code>\n"
                    f"Status: <b>{deposit.status}</b>\n"
                    f"Amount: <code>{claimed_amount} USDT</code>\n"
                    f"Invoice ID: <code>{invoice_id}</code>\n\n"
                    f"<i>Deposit was not credited because status is {deposit.status}. Please review.</i>"
                )
                for admin_id in settings.admin_telegram_ids:
                    try:
                        client.send_message(admin_id, alert_text)
                    except Exception:
                        pass
            except Exception:
                pass
        return {"ok": True, "ignored": True, "reason": "deposit_terminal_quarantined", "event_id": event_id}

    expected_crypto = deposit.deposit_amount_crypto
    if expected_crypto is None or claimed_amount.quantize(Decimal("0.01")) != expected_crypto.quantize(Decimal("0.01")):
        logger.warning(
            "cryptobot_deposit_amount_mismatch: deposit_id=%s expected=%s got=%s",
            deposit.internal_deposit_id, expected_crypto, claimed_amount,
        )
        event.status = "FAILED_AMOUNT_MISMATCH"
        event.error = f"Crypto amount mismatch: expected={expected_crypto} got={claimed_amount}"
        # Do not set event.processed_at to avoid poisoning idempotency ledger against recovery
        db.commit()
        raise HTTPException(status_code=400, detail="Crypto amount mismatch")

    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient
        sender = TelegramClient(settings)
    notifications = NotificationService(db, sender)

    deposit_svc = DepositService(db, settings, notifications)
    deposit_svc.complete_deposit(deposit, claimed_amount=deposit.amount, event=event)
    deposit.provider_status = "paid"
    deposit.raw_response = invoice_data
    event.event_type = "DEPOSIT_PAID"
    event.status = "PROCESSED_COMPLETED"
    event.processed_at = datetime.now(UTC)
    db.commit()

    return {"ok": True, "duplicate": False, "event_id": event_id, "deposit_id": deposit.internal_deposit_id}


def _cryptobot_webhook(request: Request, db: Session, settings: Settings | None = None) -> dict:
    if settings is None:
        settings = get_settings()
    from .providers.cryptobot import CryptoBotProvider

    provider = CryptoBotProvider(settings)
    raw = getattr(request.state, "raw_body", None)
    if raw is None:
        raise HTTPException(status_code=400, detail="Webhook raw body was not loaded")

    signature = request.headers.get("crypto-pay-api-signature")
    if not signature:
        logger.warning("cryptobot_webhook_missing_signature")
        raise HTTPException(status_code=401, detail="Missing webhook signature")

    if not provider.verify_webhook_signature(raw, signature):
        logger.warning("cryptobot_webhook_invalid_signature")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    payload = getattr(request.state, "webhook_payload", None)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    update_type = payload.get("update_type")
    invoice_data = payload.get("payload")
    if not isinstance(invoice_data, dict):
        return {"ok": True, "ignored": True}

    if update_type != "invoice_paid":
        return {"ok": True, "ignored": True, "reason": f"unhandled_update_type_{update_type}"}

    invoice_id = invoice_data.get("invoice_id")
    if not invoice_id:
        raise HTTPException(status_code=400, detail="Missing invoice_id in webhook payload")

    claimed_status = (invoice_data.get("status") or "").lower()
    claimed_asset = (invoice_data.get("asset") or invoice_data.get("paid_asset") or "").upper()
    claimed_amount_str = invoice_data.get("amount") or invoice_data.get("paid_amount")
    custom_payload = str(invoice_data.get("payload") or "").strip()

    event_id = f"cryptobot_{invoice_id}_{payload.get('update_id', 'paid')}"

    # Idempotency check via PaymentEvent: only completed events short-circuit
    event = db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
    if event and event.status in {"PROCESSED_COMPLETED", "PAID"}:
        return {"ok": True, "duplicate": True, "event_id": event_id}

    if event is None:
        event = PaymentEvent(
            event_id=event_id,
            event_type="cryptobot.invoice_paid",
            status="RECEIVED",
            payload=payload,
            gateway_transaction_id=str(invoice_id),
            gateway_reference=str(invoice_id),
        )
        db.add(event)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            event = db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
            if event and event.status in {"PROCESSED_COMPLETED", "PAID"}:
                return {"ok": True, "duplicate": True, "event_id": event_id}

    if claimed_status != "paid":
        event.status = "IGNORED_UNSUPPORTED_STATUS"
        db.commit()
        return {"ok": True, "ignored": True, "reason": f"status_{claimed_status}"}

    if claimed_asset != "USDT":
        event.status = "FAILED_UNSUPPORTED_ASSET"
        db.commit()
        return {"ok": True, "ignored": True, "reason": "unsupported_asset"}

    try:
        claimed_amount = Decimal(str(claimed_amount_str))
    except Exception:
        event.status = "FAILED_INVALID_AMOUNT"
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid crypto amount in webhook")

    # Routing: Order vs Deposit
    if custom_payload.startswith("deposit:"):
        dep_id = custom_payload[len("deposit:"):].strip()
        deposit = db.scalar(
            select(WalletDeposit).where(WalletDeposit.internal_deposit_id == dep_id).with_for_update()
        )
        if deposit is None:
            deposit = db.scalar(
                select(WalletDeposit).where(WalletDeposit.gateway_reference == str(invoice_id)).with_for_update()
            )
        if deposit is None:
            event.status = "IGNORED_UNKNOWN_DEPOSIT"
            db.commit()
            return {"ok": True, "ignored": True, "reason": "deposit_not_found"}

        return _process_cryptobot_deposit(db, settings, deposit, event, claimed_amount, invoice_data)

    elif custom_payload.startswith("order:"):
        ord_ref = custom_payload[len("order:"):].strip()
        order = db.scalar(
            select(Order).where(Order.internal_order_id == ord_ref).with_for_update()
        )
        if order is None:
            payment = db.scalar(
                select(Payment).where(Payment.gateway_reference == str(invoice_id)).with_for_update()
            )
            if payment:
                order = db.scalar(select(Order).where(Order.id == payment.order_id).with_for_update())

        if order is None or order.payment is None:
            event.status = "IGNORED_UNKNOWN_ORDER"
            db.commit()
            return {"ok": True, "ignored": True, "reason": "order_not_found"}

        return _process_cryptobot_order(db, settings, order, event, claimed_amount, invoice_data)

    else:
        # Fallback by invoice_id reference
        payment = db.scalar(
            select(Payment).where(Payment.gateway_reference == str(invoice_id)).with_for_update()
        )
        if payment:
            order = db.scalar(select(Order).where(Order.id == payment.order_id).with_for_update())
            if order:
                return _process_cryptobot_order(db, settings, order, event, claimed_amount, invoice_data)

        deposit = db.scalar(
            select(WalletDeposit).where(WalletDeposit.gateway_reference == str(invoice_id)).with_for_update()
        )
        if deposit:
            return _process_cryptobot_deposit(db, settings, deposit, event, claimed_amount, invoice_data)

        event.status = "IGNORED_UNKNOWN_REFERENCE"
        db.commit()
        return {"ok": True, "ignored": True, "reason": "reference_not_found"}


@router.post("/api/v1/webhooks/cryptobot")
@router.post("/webhooks/cryptobot")
async def cryptobot_webhook(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    try:
        raw = await request.body()
        request.state.raw_body = raw
        request.state.webhook_payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook body") from exc
    return _cryptobot_webhook(request, db, settings)


@admin_router.get("/products", response_model=list[ProductResponse])
def admin_products(db: Session = Depends(get_db)) -> list[ProductResponse]:
    return list(db.scalars(select(Product).order_by(Product.name)))


@admin_router.patch("/products/{product_id}/price", response_model=ProductResponse)
def admin_price(product_id: int, update: ProductPriceUpdate, db: Session = Depends(get_db)) -> ProductResponse:
    settings = get_settings()
    try:
        product = CatalogService(db, InsightXProvider(settings), settings).set_manual_price(product_id, update.price)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return product


@admin_router.patch("/products/{product_id}/active", response_model=ProductResponse)
def admin_active(product_id: int, update: ProductActiveUpdate, db: Session = Depends(get_db)) -> ProductResponse:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    product.is_active = update.is_active
    db.add(AuditLog(actor_type="admin_api", actor_id="admin_api", event_type="PRODUCT_ACTIVE_UPDATED", details={"product_id": product_id, "is_active": update.is_active}))
    db.commit()
    return product


@admin_router.patch("/products/{product_id}", response_model=ProductResponse)
def admin_product_update(product_id: int, update: ProductAdminUpdate, db: Session = Depends(get_db)) -> ProductResponse:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if update.category_id is not None and db.get(Category, update.category_id) is None:
        raise HTTPException(status_code=404, detail="Category not found")
    for field in ("name", "description", "category_id"):
        value = getattr(update, field)
        if value is not None:
            setattr(product, field, value)
    if update.price is not None:
        product.customer_price = update.price
        product.product_metadata = {**(product.product_metadata or {}), "manual_price_override": True}
    pricing_fields = {"markup_type": update.markup_type, "markup_value": update.markup_value, "payment_fee_percent": update.payment_fee_percent, "risk_reserve": update.risk_reserve, "minimum_profit": update.minimum_profit}
    if any(value is not None for value in pricing_fields.values()):
        if update.markup_type is not None and update.markup_type not in {"fixed", "percentage"}:
            raise HTTPException(status_code=422, detail="markup_type must be fixed or percentage")
        rule = db.scalar(select(PricingRule).where(PricingRule.product_id == product.id))
        if rule is None:
            rule = PricingRule(product_id=product.id, markup_type=update.markup_type or "fixed", markup_value=update.markup_value or 0, payment_fee_percent=update.payment_fee_percent or 0, risk_reserve=update.risk_reserve or 0, minimum_profit=update.minimum_profit or 0)
            db.add(rule)
        else:
            for field, value in pricing_fields.items():
                if value is not None:
                    setattr(rule, field, value)
    db.add(AuditLog(actor_type="admin_api", actor_id="admin_api", event_type="PRODUCT_UPDATED", details={"product_id": product_id}))
    db.commit()
    return product


@admin_router.post("/catalog/sync")
def admin_catalog_sync(
    provider: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """Trigger a catalog sync for one or all configured providers.

    Query params:
        provider: Optional slug ("insightx" or "reseller").
                  If omitted, all active configured providers are synced.

    Returns:
        {"results": [{"provider": slug, "synced": count, "saleable": n, "unavailable": n}]}
    """
    settings = get_settings()
    results = []

    # Determine which providers to sync.
    if provider:
        from .providers.registry import normalize_provider_slug
        norm_slug = normalize_provider_slug(provider)
        prov_rows = list(db.scalars(select(Provider).where(Provider.slug == norm_slug, Provider.is_active.is_(True))))
        if not prov_rows:
            raise HTTPException(status_code=404, detail=f"Provider {provider!r} not found or inactive")

    else:
        prov_rows = list(db.scalars(select(Provider).where(Provider.is_active.is_(True))))

    for prov_row in prov_rows:
        try:
            supplier = get_supplier_provider(prov_row, settings)
        except (RuntimeError, ValueError) as exc:
            results.append({"provider": prov_row.slug, "error": str(exc)})
            continue
        try:
            result = CatalogService(db, supplier, settings).sync(provider_row=prov_row)
            results.append({
                "provider": prov_row.slug,
                "synced": result.updated,
                "fetched": result.fetched,
                "saleable": result.saleable,
                "unavailable": result.unavailable,
            })
        except Exception as exc:
            logger.exception("admin_catalog_sync_failed: provider=%s", prov_row.slug)
            results.append({"provider": prov_row.slug, "error": str(exc)})

    # Raise 502 only if every provider failed.
    if results and all("error" in r for r in results):
        raise HTTPException(status_code=502, detail="All provider catalog syncs failed", headers={"X-Errors": str(results)})

    return {"results": results}


@admin_router.get("/catalog/changes", response_model=list[CatalogChangeResponse])
def admin_list_catalog_changes(
    provider_id: int | None = None,
    change_type: str | None = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
) -> list[CatalogChangeResponse]:
    """List pending catalog changes awaiting admin review and approval."""
    service = CatalogApprovalService(db)
    return service.list_pending_changes(provider_id=provider_id, change_type=change_type, page=page, page_size=page_size)


@admin_router.post("/catalog/changes/{change_id}/approve", response_model=CatalogChangeResponse)
def admin_approve_catalog_change(
    change_id: int,
    action: CatalogChangeActionRequest | None = None,
    db: Session = Depends(get_db),
) -> CatalogChangeResponse:
    """Approve a pending catalog change and publish it to the official catalog."""
    service = CatalogApprovalService(db)
    note = action.note if action else None
    try:
        return service.approve_change(change_id=change_id, admin_id=None, note=note, overrides=action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@admin_router.post("/catalog/changes/{change_id}/reject", response_model=CatalogChangeResponse)
def admin_reject_catalog_change(
    change_id: int,
    action: CatalogChangeActionRequest | None = None,
    db: Session = Depends(get_db),
) -> CatalogChangeResponse:
    """Reject a pending catalog change without modifying the official catalog."""
    service = CatalogApprovalService(db)
    note = action.note if action else None
    try:
        return service.reject_change(change_id=change_id, admin_id=None, note=note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@admin_router.get("/orders", response_model=list[OrderResponse])
def admin_orders(
    order_id: str | None = None,
    telegram_user_id: int | None = None,
    payment_id: str | None = None,
    supplier_order_id: str | None = None,
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    query = select(Order).options(joinedload(Order.payment), joinedload(Order.supplier_order)).order_by(Order.created_at.desc()).limit(200)
    if order_id:
        query = query.where(Order.internal_order_id == order_id)
    if telegram_user_id:
        query = query.where(Order.user.has(telegram_user_id=telegram_user_id))
    if payment_id:
        query = query.where(Order.payment.has(Payment.gateway_transaction_id == payment_id))
    if supplier_order_id:
        query = query.where(Order.supplier_order.has(SupplierOrder.supplier_order_id == supplier_order_id))
    return list(db.scalars(query))


@admin_router.post("/orders/{order_id}/retry", response_model=OrderResponse)
def admin_retry(order_id: int, db: Session = Depends(get_db)) -> OrderResponse:
    settings = get_settings()
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    # Phase 3: self-resolving mode -- reads SupplierOrder.provider_id from DB,
    # resolves the correct provider via ProviderRegistry. Never hardcodes InsightX.
    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient

        sender = TelegramClient(settings)
    notifications = NotificationService(db, sender)
    service = FulfillmentService(db, settings=settings, notifications=notifications)
    try:
        return service.retry_order(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@admin_router.get("/finance/summary")
def finance_summary(db: Session = Depends(get_db)) -> dict:
    gross = db.scalar(select(func.coalesce(func.sum(Order.customer_amount), 0)).where(Order.status.in_(["FULFILLED", "PAYMENT_CONFIRMED", "FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])))
    supplier = db.scalar(select(func.coalesce(func.sum(Order.supplier_cost), 0)).where(Order.status == "FULFILLED"))
    fees = db.scalar(select(func.coalesce(func.sum(Order.payment_fee), 0)).where(Order.status.in_(["FULFILLED", "PAYMENT_CONFIRMED", "FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])))
    gross_profit = db.scalar(select(func.coalesce(func.sum(Order.gross_profit), 0)).where(Order.status.in_(["FULFILLED", "PAYMENT_CONFIRMED", "FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])))
    refunds = db.scalar(select(func.coalesce(func.sum(RefundTransaction.amount), 0)).where(RefundTransaction.status == "COMPLETED"))
    net_profit = db.scalar(select(func.coalesce(func.sum(Order.net_profit), 0)).where(Order.status.in_(["FULFILLED", "PAYMENT_CONFIRMED", "FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])))
    return {"gross_sales": gross, "supplier_costs": supplier, "payment_fees": fees, "gross_profit": gross_profit, "refunds": refunds, "net_profit_estimate": (net_profit or 0) - (refunds or 0), "currency": get_settings().default_currency}


@admin_router.get("/supplier/health")
def supplier_health(db: Session = Depends(get_db)) -> dict:
    """Return health and balance status for every active configured provider."""
    settings = get_settings()
    prov_rows = list(db.scalars(select(Provider).where(Provider.is_active.is_(True))))
    providers_status = []

    for prov_row in prov_rows:
        try:
            supplier = get_supplier_provider(prov_row, settings)
        except RuntimeError:
            providers_status.append({"provider": prov_row.slug, "configured": False, "status": "unconfigured"})
            continue
        except ValueError:
            providers_status.append({"provider": prov_row.slug, "configured": False, "status": "unknown_slug"})
            continue
        try:
            balance = supplier.get_balance()
            providers_status.append({
                "provider": prov_row.slug,
                "configured": True,
                "status": "ok",
                "balance": balance.get("balance") or balance.get("amount"),
                "currency": balance.get("currency"),
            })
        except Exception as exc:
            providers_status.append({
                "provider": prov_row.slug,
                "configured": True,
                "status": "error",
                "error": type(exc).__name__,
            })

    # Backward-compat: also include the top-level "configured" flag for InsightX.
    insightx_entry = next((p for p in providers_status if p["provider"] == "insightx"), None)
    return {
        "configured": settings.supplier_is_configured(),
        "providers": providers_status,
        # Legacy field for any existing monitoring that checks ["status"] directly.
        "status": insightx_entry["status"] if insightx_entry else "unconfigured",
    }


router.include_router(admin_router)
