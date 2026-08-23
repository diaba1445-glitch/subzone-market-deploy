from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from .config import Settings
from .db import SessionLocal
from .models import Order, Payment
from .providers.insightx import InsightXProvider
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .services.catalog import CatalogService
from .services.fulfillment import FulfillmentService
from .services.notifications import NotificationService
from .services.payments import PaymentService

logger = logging.getLogger(__name__)


async def run_periodic_jobs(settings: Settings, stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    # Initialize last_sync so the very first eligibility check triggers immediately.
    # Using loop.time() - catalog_sync_seconds means:
    #   now (≈0) - last_sync (≈ -900) = 900 >= 900  → True on the first iteration.
    # After a successful sync, last_sync = now, so the interval resets to
    # catalog_sync_seconds from that point forward.
    last_sync = loop.time() - float(settings.catalog_sync_seconds)
    while not stop_event.is_set():
        now = loop.time()
        if settings.supplier_is_configured() and now - last_sync >= settings.catalog_sync_seconds:
            db = SessionLocal()
            try:
                CatalogService(db, InsightXProvider(settings), settings).sync()
                last_sync = now
            except Exception:
                logger.exception("catalog_sync_failed")
            finally:
                db.close()
        if settings.supplier_is_configured():
            db = SessionLocal()
            try:
                order_ids = list(db.scalars(select(Order.id).where(Order.status.in_(["FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])).limit(100)))
            finally:
                db.close()
            for order_id in order_ids:
                db = SessionLocal()
                try:
                    FulfillmentService(db, InsightXProvider(settings), settings, NotificationService(db)).fulfill_order(order_id)
                except Exception:
                    logger.exception("fulfillment_poll_failed", extra={"fields": {"order_id": order_id}})
                finally:
                    db.close()
        if settings.payment_is_configured():
            db = SessionLocal()
            try:
                payment_ids = list(db.scalars(select(Payment.id).where(Payment.status == "PENDING", Payment.gateway_transaction_id.is_not(None)).limit(100)))
            finally:
                db.close()
            logger.info("payment_poll_tick: pending_count=%d", len(payment_ids))
            for payment_id in payment_ids:
                db = SessionLocal()
                try:
                    provider = Sha7nawyPaymentProvider(settings)
                    payment_service = PaymentService(db, provider, settings)

                    # DIAGNOSTIC: log payment reference (not the key/secret)
                    payment = db.get(Payment, payment_id)
                    ref = payment.gateway_reference if payment else "?"
                    tx_id = payment.gateway_transaction_id if payment else "?"
                    order_id = payment.order_id if payment else "?"
                    logger.info(
                        "payment_poll_status_attempt: payment_id=%s order_id=%s tx_suffix=...%s ref_suffix=...%s",
                        payment_id,
                        order_id,
                        str(tx_id)[-6:] if tx_id else "?",
                        str(ref)[-6:] if ref else "?",
                    )

                    result = payment_service.get_payment_status(payment_id)

                    logger.info(
                        "payment_poll_status_result: payment_id=%s order_id=%s provider_status=%r in_terminal=%s",
                        payment_id,
                        order_id,
                        result.status,
                        result.status in {"completed", "rejected", "failed"},
                    )

                    if result.status in {"completed", "rejected", "failed"}:
                        payment = db.get(Payment, payment_id)
                        if payment and payment.gateway_transaction_id:
                            payload = {"event": "transaction.updated", "transaction": {"id": payment.gateway_transaction_id, "reference": payment.gateway_reference, "status": result.status, "amount": str(result.amount)}}
                            fulfillment = FulfillmentService(db, InsightXProvider(settings), settings, NotificationService(db))
                            webhook_result = PaymentService(db, provider, settings, fulfillment, NotificationService(db)).process_webhook(payload, str(payload).encode(), {})
                            logger.info(
                                "payment_poll_webhook_processed: payment_id=%s order_id=%s result=%s",
                                payment_id,
                                order_id,
                                webhook_result,
                            )
                except Exception as exc:
                    # Upgrade to WARNING so non-trivial failures appear in Railway logs.
                    # Pending/in-progress confirmation responses are normal for wallet flows.
                    logger.warning(
                        "payment_confirmation_poll_failed: payment_id=%s exc_type=%s exc=%s",
                        payment_id,
                        type(exc).__name__,
                        str(exc)[:200],
                        exc_info=True,
                    )
                finally:
                    db.close()

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.fulfillment_poll_seconds)
        except asyncio.TimeoutError:
            continue
