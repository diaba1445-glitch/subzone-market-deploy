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
            for payment_id in payment_ids:
                db = SessionLocal()
                try:
                    provider = Sha7nawyPaymentProvider(settings)
                    payment_service = PaymentService(db, provider, settings)
                    result = payment_service.confirm_payment(payment_id)
                    if result.status in {"completed", "rejected", "failed"}:
                        payment = db.get(Payment, payment_id)
                        if payment and payment.gateway_transaction_id:
                            payload = {"event": "transaction.updated", "transaction": {"id": payment.gateway_transaction_id, "reference": payment.gateway_reference, "status": result.status, "amount": str(result.amount)}}
                            fulfillment = FulfillmentService(db, InsightXProvider(settings), settings, NotificationService(db))
                            PaymentService(db, provider, settings, fulfillment, NotificationService(db)).process_webhook(payload, str(payload).encode(), {})
                except Exception:
                    # Pending/expired confirmation responses are normal for wallet flows.
                    logger.debug("payment_confirmation_poll_skipped", exc_info=True)
                finally:
                    db.close()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.fulfillment_poll_seconds)
        except asyncio.TimeoutError:
            continue
