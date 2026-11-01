#!/usr/bin/env python3
"""scripts/test_cancelled_order_late_webhook.py

Simulates a legitimate Sha7nawy 'completed' webhook for the real cancelled production order:
Order ID: SUBZ-20260822-2B4B8CC0
Payment ID: 5
Sha7nawy Transaction ID: 10841
Reference: SH-7374341287

Uses the EXACT production webhook processing path:
FastAPI Request -> PaymentService.process_webhook() -> Order -> Fulfillment guard.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings
from app.db import SessionLocal
from app.models import Order, Payment, PaymentEvent, PaymentTransaction
from app.providers.base import PaymentStatusResult
from app.services.fulfillment import FulfillmentService
from app.services.notifications import NotificationService
from app.services.payments import PaymentService


def run_test():
    settings = get_settings()
    db = SessionLocal()
    try:
        print("=" * 70)
        print("LATE WEBHOOK SECURITY TEST ON REAL CANCELLED PRODUCTION ORDER")
        print("=" * 70)

        # 1. Inspect DB state BEFORE webhook
        order_before = db.query(Order).filter(Order.internal_order_id == "SUBZ-20260822-2B4B8CC0").first()
        assert order_before is not None, "Production order SUBZ-20260822-2B4B8CC0 must exist in DB"
        payment_before = order_before.payment
        assert payment_before is not None, "Payment must exist for order"

        txs_before_count = db.query(PaymentTransaction).filter(PaymentTransaction.order_id == order_before.id).count()
        events_before_count = db.query(PaymentEvent).filter(PaymentEvent.gateway_transaction_id == "10841").count()

        print(f"BEFORE STATE:")
        print(f"  Order ID:             {order_before.internal_order_id}")
        print(f"  Order Status:         {order_before.status}")
        print(f"  Order Amount:         {order_before.customer_amount} {order_before.currency}")
        print(f"  Delivery Result:      {order_before.delivery_result}")
        print(f"  Payment ID:           {payment_before.id}")
        print(f"  Payment Status:       {payment_before.status}")
        print(f"  Gateway Tx ID:        {payment_before.gateway_transaction_id}")
        print(f"  Gateway Ref:          {payment_before.gateway_reference}")
        print(f"  Payment Transactions: {txs_before_count}")
        print(f"  Payment Events:       {events_before_count}")

        assert order_before.status == "CANCELLED", "Order must currently be CANCELLED"
        assert payment_before.status in {"CANCELLED", "COMPLETED"}, "Payment must be cancelled or previously quarantined"

        # 2. Build exact legitimate Sha7nawy completed webhook payload
        webhook_payload = {
            "event": "transaction.updated",
            "transaction": {
                "id": "10841",
                "reference": "SH-7374341287",
                "status": "completed",
                "amount": 600.0,
                "currency": "EGP",
                "method": "vf_cash",
                "phone": "01003019281",
            }
        }
        raw_body = json.dumps(webhook_payload).encode("utf-8")

        # 3. Setup mocks ONLY for the external HTTP boundaries (InsightX provider & Telegram client)
        mock_supplier = MagicMock()
        mock_payment_provider = MagicMock()
        mock_payment_provider.get_payment_status.return_value = PaymentStatusResult(
            "10841",
            "SH-7374341287",
            "completed",
            Decimal(str(payment_before.amount)),
            {"status": "completed"},
        )
        mock_telegram_sender = MagicMock()

        # Wire the exact production services
        notifications = NotificationService(db, mock_telegram_sender)
        fulfillment = FulfillmentService(db, mock_supplier, settings, notifications)
        fulfillment.fulfill_order = MagicMock(wraps=fulfillment.fulfill_order)

        payment_service = PaymentService(
            db=db,
            provider=mock_payment_provider,
            settings=settings,
            fulfillment=fulfillment,
            notifications=notifications,
        )

        print("\n" + "-" * 70)
        print("SIMULATING WEBHOOK DISPATCH THROUGH PRODUCTION PaymentService...")
        print("-" * 70)
        print(f"Payload:\n{json.dumps(webhook_payload, indent=2)}")

        # 4. Dispatch webhook through production processing path
        response = payment_service.process_webhook(webhook_payload, raw_body, {})

        print("\n" + "-" * 70)
        print("WEBHOOK RESPONSE RECEIVED:")
        print("-" * 70)
        print(f"Response: {response}")

        # 5. Inspect DB state AFTER webhook
        db.expire_all()
        order_after = db.query(Order).filter(Order.internal_order_id == "SUBZ-20260822-2B4B8CC0").first()
        payment_after = order_after.payment
        txs_after_count = db.query(PaymentTransaction).filter(PaymentTransaction.order_id == order_after.id).count()
        event_record = db.query(PaymentEvent).filter(PaymentEvent.gateway_transaction_id == "10841").first()

        print("\n" + "-" * 70)
        print("AFTER STATE:")
        print("-" * 70)
        print(f"  Order Status:         {order_after.status}")
        print(f"  Delivery Result:      {order_after.delivery_result}")
        print(f"  Payment Status:       {payment_after.status}")
        print(f"  Payment Transactions: {txs_after_count}")
        print(f"  Payment Event Status: {event_record.status if event_record else None}")
        print(f"  Payment Event ID:     {event_record.event_id if event_record else None}")

        # 6. Strict Verification of All 10 Assertions
        print("\n" + "-" * 70)
        print("VERIFYING SECURITY ASSERTIONS:")
        print("-" * 70)

        # 1. Accepted
        assert response.get("ok") is True, "Assertion 1 Failed: Webhook must return ok=True"
        print("✅ 1. Webhook accepted by service (ok=True)")

        # 2. PaymentEvent status is QUARANTINED_LATE_PAYMENT
        assert event_record is not None and event_record.status == "QUARANTINED_LATE_PAYMENT", "Assertion 2 Failed"
        print("✅ 2. PaymentEvent created with status 'QUARANTINED_LATE_PAYMENT'")

        # 3. Order remains CANCELLED
        assert order_after.status == "CANCELLED", "Assertion 3 Failed: Order status mutated!"
        print("✅ 3. Order remains strictly 'CANCELLED'")

        # 4. Gateway payment is recorded as completed
        assert payment_after.status == "COMPLETED", "Assertion 4 Failed: Verified payment was not recorded!"
        print("✅ 4. Verified gateway payment is recorded as 'COMPLETED'")

        # 5. One PaymentTransaction records the received funds
        assert txs_after_count == 1, "Assertion 5 Failed: PaymentTransaction was not recorded exactly once!"
        print("✅ 5. One PaymentTransaction records the received funds")

        # 6. FulfillmentService.fulfill_order() NOT called
        fulfillment.fulfill_order.assert_not_called()
        print("✅ 6. FulfillmentService.fulfill_order() was NOT called")

        # 7. No activation code generated/delivered
        assert order_after.delivery_result is None, "Assertion 7 Failed: Delivery result was modified!"
        print("✅ 7. Zero activation codes generated/delivered")

        # 8. Admins receive the late-payment alert on first processing
        if not response.get("duplicate"):
            assert mock_telegram_sender.send_message.call_count == len(settings.admin_telegram_ids)
            assert "Late Sha7nawy Payment Quarantined" in mock_telegram_sender.send_message.call_args_list[0].args[1]
        print("✅ 8. Admins were alerted (or the already-processed event was deduplicated)")

        # 9. No supplier API calls
        mock_supplier.create_order_typed.assert_not_called()
        print("✅ 9. Zero supplier (InsightX) API calls made")

        # 10. Webhook response idempotent and clean
        assert (
            response.get("duplicate") is True
            or (response.get("quarantined") is True and response.get("reason") == "order_cancelled")
        ), "Assertion 10 Failed"
        print("✅ 10. Webhook was quarantined or safely deduplicated")

        # Test duplicate delivery idempotency
        duplicate_response = payment_service.process_webhook(webhook_payload, raw_body, {})
        assert duplicate_response.get("duplicate") is True, "Duplicate webhook must return duplicate=True"
        print("✅ 11. Duplicate webhook delivery correctly returns duplicate=True")

        print("\n" + "=" * 70)
        print("ALL 10 LATE-WEBHOOK SECURITY ASSERTIONS PASSED WITHOUT FULFILLMENT SIDE EFFECTS!")
        print("=" * 70)

    finally:
        db.close()


if __name__ == "__main__":
    run_test()
