from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Category, Order, Payment, Product, Provider, SupplierOrder, User
from app.providers.base import SupplierOrderResult
from app.services.fulfillment import FulfillmentService, _build_delivery_message
from app.services.notifications import NotificationService
from app.state_machine import OrderStatus
from app.telegram import TelegramBot
from tests.conftest import MockTelegramClient


def _make_provider(db: Session, slug: str = "reseller", name: str = "Reseller Provider", pk: int = 2) -> Provider:
    prov = db.get(Provider, pk)
    if prov is None:
        prov = Provider(id=pk, slug=slug, name=name, is_active=True)
        db.add(prov)
        db.flush()
    return prov


def _make_user(db: Session, telegram_user_id: int = 998877) -> User:
    user = db.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
    if user is None:
        user = User(
            telegram_user_id=telegram_user_id,
            first_name="TestBuyer",
            username="testbuyer",
        )
        db.add(user)
        db.flush()
    return user


def _make_product(db: Session, provider: Provider, supplier_cost: Decimal = Decimal("50.00")) -> Product:
    cat = db.scalar(select(Category).where(Category.slug == "test-cat"))
    if cat is None:
        cat = Category(name="Test Category", slug="test-cat")
        db.add(cat)
        db.flush()
    prod = Product(
        name="Test Subscription",
        description="Premium subscription",
        customer_price=Decimal("100.00"),
        supplier_cost=supplier_cost,
        currency="EGP",
        is_active=True,
        store_visible=True,
        provider_id=provider.id,
        supplier_product_id="101",
        category_id=cat.id,
    )
    db.add(prod)
    db.flush()
    return prod


def _make_order(db: Session, user: User, product: Product, status: str = OrderStatus.FULFILLMENT_PENDING.value) -> Order:
    order = Order(
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        customer_price=product.customer_price,
        customer_amount=product.customer_price,
        supplier_cost=product.supplier_cost,
        currency="EGP",
        payment_fee=Decimal("3.00"),
        risk_reserve=Decimal("2.00"),
        gross_profit=Decimal("45.00"),
        net_profit=Decimal("45.00"),
        status=status,
        internal_order_id=f"SUB-TEST-{user.telegram_user_id}",
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=f"pay_idem_{order.id}",
        amount=order.customer_amount,
        currency="EGP",
        status="COMPLETED",
        wallet_method="vodafone",
        wallet_number_last4="1234",
        gateway_transaction_id=f"tx_{order.id}",
        gateway_reference=f"ref_{order.id}",
    )
    db.add(payment)
    db.flush()
    return order


# ===========================================================================
# 1. Message Formatting Tests
# ===========================================================================

class TestDeliveryMessageFormatting:
    def test_build_delivery_message_codes_only(self):
        result = {
            "codes": ["KEY-AAAA-1111", "KEY-BBBB-2222"],
            "code_count": 2,
        }
        msg = _build_delivery_message(result)
        assert "✅ Your digital product is ready!" in msg
        assert "🔑 `KEY-AAAA-1111`" in msg
        assert "🔑 `KEY-BBBB-2222`" in msg
        assert "Please keep your activation code(s) safe." in msg
        assert "Delivery Instructions:" not in msg

    def test_build_delivery_message_instructions_only(self):
        result = {
            "delivery_instructions": "Join team at https://example.com/invite/xyz",
        }
        msg = _build_delivery_message(result)
        assert "✅ Your digital product is ready!" in msg
        assert "📋 Delivery Instructions:\nJoin team at https://example.com/invite/xyz" in msg
        assert "Contact Support if you have any issues." in msg
        assert "🔑" not in msg

    def test_build_delivery_message_codes_and_instructions(self):
        result = {
            "codes": ["REDEEM-999"],
            "delivery_instructions": "Visit https://app.example.com/redeem and enter your code.",
        }
        msg = _build_delivery_message(result)
        assert "✅ Your digital product is ready!" in msg
        assert "🔑 `REDEEM-999`" in msg
        assert "📋 Delivery Instructions:\nVisit https://app.example.com/redeem and enter your code." in msg
        assert "Please keep your activation code(s) safe." in msg

    def test_build_delivery_message_url_code(self):
        url = "https://serviceactivation.google.com/subscription/new/AQCPiiHw...0MgY1Q=="
        result = _build_delivery_message(
            {
                "codes": [url],
            }
        )
        assert f"  🔑 {url}" in result
        assert f"`{url}`" not in result
        assert not result.endswith("`")
        assert not result.endswith("'")

    @pytest.mark.parametrize(
        "value",
        [
            "'https://serviceactivation.google.com/subscription/new/test'",
            "`https://serviceactivation.google.com/subscription/new/test`",
            '"https://serviceactivation.google.com/subscription/new/test"',
        ],
    )
    def test_build_delivery_message_sanitizes_wrapped_url(self, value):
        url = "https://serviceactivation.google.com/subscription/new/test"
        result = _build_delivery_message({"codes": [value]})
        assert f"  🔑 {url}" in result
        assert "`" not in result
        assert "'" not in result
        assert '"' not in result

    def test_build_delivery_message_standard_code(self):
        result = _build_delivery_message(
            {"codes": ["KEY-AAAA-1111"]}
        )
        assert "  🔑 `KEY-AAAA-1111`" in result

    def test_build_delivery_message_mixed_codes_and_urls(self):
        url = "https://serviceactivation.google.com/subscription/new/test"
        result = _build_delivery_message(
            {
                "codes": [
                    "KEY-AAAA-1111",
                    url,
                ]
            }
        )
        assert "  🔑 `KEY-AAAA-1111`" in result
        assert f"  🔑 {url}" in result

    def test_build_delivery_message_empty_and_none(self):
        assert _build_delivery_message({}) == "✅ Your order is ready!\n\nUse My Orders to view your delivery."
        assert _build_delivery_message({"codes": []}) == "✅ Your order is ready!\n\nUse My Orders to view your delivery."
        assert _build_delivery_message({"codes": [], "delivery_instructions": "   "}) == "✅ Your order is ready!\n\nUse My Orders to view your delivery."


# ===========================================================================
# 2. Telegram Bot UI Rendering (_show_order)
# ===========================================================================

class TestShowOrderRendering:
    def test_show_order_with_codes_only(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=111222)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLED")
        order.delivery_result = {"codes": ["ACT-CODE-123"], "code_count": 1}
        db.commit()

        client = MockTelegramClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        bot._show_order(chat_id=111222, db=db, telegram_user_id=111222, order_id=order.id)

        assert len(client.sent_messages) == 1
        text = client.sent_messages[0]["text"]
        assert "🎁 Your Activation Code(s):" in text
        assert "🔑 ACT-CODE-123" in text
        assert "Delivery Instructions:" not in text

    def test_show_order_with_instructions_only(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=222333)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLED")
        order.delivery_result = {"delivery_instructions": "Check your email for the team invite link."}
        db.commit()

        client = MockTelegramClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        bot._show_order(chat_id=222333, db=db, telegram_user_id=222333, order_id=order.id)

        assert len(client.sent_messages) == 1
        text = client.sent_messages[0]["text"]
        assert "📋 Delivery Instructions:\nCheck your email for the team invite link." in text
        assert "🎁 Your Activation Code(s):" not in text

    def test_show_order_with_codes_and_instructions(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=333444)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLED")
        order.delivery_result = {
            "codes": ["KEY-456"],
            "delivery_instructions": "Go to activate.example.com",
        }
        db.commit()

        client = MockTelegramClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        bot._show_order(chat_id=333444, db=db, telegram_user_id=333444, order_id=order.id)

        assert len(client.sent_messages) == 1
        text = client.sent_messages[0]["text"]
        assert "🎁 Your Activation Code(s):" in text
        assert "🔑 KEY-456" in text
        assert "📋 Delivery Instructions:\nGo to activate.example.com" in text

    def test_show_order_with_url_code(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=555666)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLED")
        url = "https://serviceactivation.google.com/subscription/new/AQCPiiHw...0MgY1Q=="
        order.delivery_result = {"codes": [url], "code_count": 1}
        db.commit()

        client = MockTelegramClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        bot._show_order(chat_id=555666, db=db, telegram_user_id=555666, order_id=order.id)

        assert len(client.sent_messages) == 1
        text = client.sent_messages[0]["text"]
        assert "🎁 Your Activation Code(s):" in text
        assert f"🔑 {url}" in text
        assert f"`{url}`" not in text

    @pytest.mark.parametrize(
        "value",
        [
            "'https://serviceactivation.google.com/subscription/new/test'",
            "`https://serviceactivation.google.com/subscription/new/test`",
            '"https://serviceactivation.google.com/subscription/new/test"',
        ],
    )
    def test_show_order_with_wrapped_url(self, db, settings, value):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=666777)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLED")
        url = "https://serviceactivation.google.com/subscription/new/test"
        order.delivery_result = {"codes": [value], "code_count": 1}
        db.commit()

        client = MockTelegramClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        bot._show_order(chat_id=666777, db=db, telegram_user_id=666777, order_id=order.id)

        assert len(client.sent_messages) == 1
        text = client.sent_messages[0]["text"]
        assert f"🔑 {url}" in text
        assert "`" not in text
        assert "'" not in text
        assert '"' not in text


# ===========================================================================
# 3. Background Worker Dependency Injection & Fulfillment Notifications
# ===========================================================================

class TestBackgroundJobsDependencyInjection:
    @pytest.mark.asyncio
    async def test_run_periodic_jobs_fulfillment_polling_notifies_telegram(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=444555)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLMENT_PENDING")
        db.commit()

        test_settings = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:token_123",
            support_bot_token="",
            support_group_chat_id=None,
            support_channel_chat_id=None,
            support_general_thread_id=None,
            reseller_api_base_url="https://test.reseller.com",
            reseller_api_key="rsk_test",
            supplier_configured=True,
            reseller_configured=True,
            catalog_sync_seconds=999999,
            fulfillment_poll_seconds=5,
            min_profit=Decimal("0"),
        )

        mock_tg_client = MockTelegramClient()
        stop_event = asyncio.Event()

        # Stop after 1 iteration
        async def trigger_stop():
            await asyncio.sleep(0.05)
            stop_event.set()

        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="supp_order_777",
            status="COMPLETED",
            delivery_result={
                "codes": ["ACTIVATION-CODE-777"],
                "code_count": 1,
                "delivery_instructions": "Use in your dashboard",
            },
            raw={},
        )

        with (
            patch("app.jobs.SessionLocal", return_value=db),
            patch("app.services.fulfillment.get_supplier_provider", return_value=mock_supplier),
            patch("app.telegram.TelegramClient", return_value=mock_tg_client),
        ):
            from app.jobs import run_periodic_jobs

            asyncio.create_task(trigger_stop())
            await run_periodic_jobs(test_settings, stop_event)

        # Reload order from DB
        fresh_order = db.get(Order, order.id)
        assert fresh_order.status == "FULFILLED"
        assert len(mock_tg_client.sent_messages) == 1
        sent = mock_tg_client.sent_messages[0]
        assert sent["chat_id"] == 444555
        assert "ACTIVATION-CODE-777" in sent["text"]
        assert "Use in your dashboard" in sent["text"]

    @pytest.mark.asyncio
    async def test_run_periodic_jobs_payment_polling_notifies_telegram(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=555666)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="PAYMENT_PENDING")
        payment = db.scalar(select(Payment).where(Payment.order_id == order.id))
        payment.status = "PENDING"
        payment.wallet_method = "vf_cash"
        db.commit()

        test_settings = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:token_123",
            support_bot_token="",
            support_group_chat_id=None,
            support_channel_chat_id=None,
            support_general_thread_id=None,
            payment_gateway_base_url="https://pay.example.com",
            payment_gateway_public_key="pk_test",
            payment_gateway_secret_key="sk_test",
            payment_gateway_webhook_verify_status=False,
            insightx_api_key="ixk_test",
            reseller_api_key="rsk_test",
            catalog_sync_seconds=999999,
            fulfillment_poll_seconds=5,
            min_profit=Decimal("0"),
        )

        mock_tg_client = MockTelegramClient()
        stop_event = asyncio.Event()

        async def trigger_stop():
            await asyncio.sleep(0.05)
            stop_event.set()

        mock_payment_status = MagicMock()
        mock_payment_status.status = "completed"
        mock_payment_status.amount = Decimal("100.00")
        mock_payment_status.reference = payment.gateway_reference

        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="supp_999",
            status="COMPLETED",
            delivery_result={"codes": ["KEY-PAID-999"], "code_count": 1},
            raw={},
        )

        with (
            patch("app.jobs.SessionLocal", return_value=db),
            patch("app.services.fulfillment.get_supplier_provider", return_value=mock_supplier),
            patch("app.telegram.TelegramClient", return_value=mock_tg_client),
            patch("app.services.payments.PaymentService.get_payment_status", return_value=mock_payment_status),
        ):
            from app.jobs import run_periodic_jobs

            asyncio.create_task(trigger_stop())
            await run_periodic_jobs(test_settings, stop_event)

        fresh_order = db.get(Order, order.id)
        assert fresh_order.status == "FULFILLED"
        # Payment confirmed + order completed notifications
        assert len(mock_tg_client.sent_messages) >= 1
        delivery_msg = next((m for m in mock_tg_client.sent_messages if "KEY-PAID-999" in m["text"]), None)
        assert delivery_msg is not None
        assert delivery_msg["chat_id"] == 555666

    @pytest.mark.asyncio
    async def test_run_periodic_jobs_sender_is_none_when_token_missing(self, db, settings):
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=666777)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLMENT_PENDING")
        db.commit()

        test_settings = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="",  # Unset
            support_bot_token="",
            support_group_chat_id=None,
            support_channel_chat_id=None,
            support_general_thread_id=None,
            reseller_api_key="rsk_test",
            catalog_sync_seconds=999999,
            fulfillment_poll_seconds=5,
            min_profit=Decimal("0"),
        )

        stop_event = asyncio.Event()

        async def trigger_stop():
            await asyncio.sleep(0.05)
            stop_event.set()

        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="supp_order_no_token",
            status="COMPLETED",
            delivery_result={"codes": ["KEY-NO-TOKEN"], "code_count": 1},
            raw={},
        )

        with (
            patch("app.jobs.SessionLocal", return_value=db),
            patch("app.services.fulfillment.get_supplier_provider", return_value=mock_supplier),
        ):
            from app.jobs import run_periodic_jobs

            asyncio.create_task(trigger_stop())
            await run_periodic_jobs(test_settings, stop_event)

        fresh_order = db.get(Order, order.id)
        assert fresh_order.status == "FULFILLED"


# ===========================================================================
# 4. Admin Retry Notification & Deduplication
# ===========================================================================

class TestAdminRetryAndDeduplication:
    def test_admin_retry_triggers_delivery_notification(self, db, settings):
        from datetime import UTC, datetime
        from app.api import admin_retry

        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=777888)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLMENT_REVIEW")
        order.payment_confirmed_at = datetime.now(UTC)
        db.commit()

        mock_tg_client = MockTelegramClient()
        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="retry_99",
            status="COMPLETED",
            delivery_result={
                "codes": ["RETRY-CODE-SUCCESS"],
                "code_count": 1,
            },
            raw={},
        )

        test_settings = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:token_admin",
            min_profit=Decimal("0"),
        )

        with (
            patch("app.api.get_settings", return_value=test_settings),
            patch("app.telegram.TelegramClient", return_value=mock_tg_client),
            patch("app.services.fulfillment.get_supplier_provider", return_value=mock_supplier),
        ):
            admin_retry(order.id, db=db)

        db.refresh(order)
        assert order.status == "FULFILLED"
        assert len(mock_tg_client.sent_messages) == 1
        assert "RETRY-CODE-SUCCESS" in mock_tg_client.sent_messages[0]["text"]
        assert mock_tg_client.sent_messages[0]["chat_id"] == 777888

    def test_instructions_only_delivery_notification_regression(self, db, settings):
        """Important regression: order with no codes but valid delivery instructions sends Telegram message."""
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=888999)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLMENT_PENDING")
        db.commit()

        mock_tg_client = MockTelegramClient()
        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="invite_order_123",
            status="COMPLETED",
            delivery_result={
                "delivery_instructions": "You have been added to the team workspace. Check your inbox.",
            },
            raw={},
        )

        notifications = NotificationService(db, mock_tg_client)
        svc = FulfillmentService(db, mock_supplier, settings, notifications=notifications)
        svc.fulfill_order(order.id)

        db.refresh(order)
        assert order.status == "FULFILLED"
        assert len(mock_tg_client.sent_messages) == 1
        assert "You have been added to the team workspace" in mock_tg_client.sent_messages[0]["text"]

    def test_no_duplicate_notifications_on_subsequent_fulfillment(self, db, settings):
        """Notification deduplication ensures already sent delivery messages are not resent."""
        prov = _make_provider(db)
        user = _make_user(db, telegram_user_id=999000)
        prod = _make_product(db, prov)
        order = _make_order(db, user, prod, status="FULFILLMENT_PENDING")
        db.commit()

        mock_tg_client = MockTelegramClient()
        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="supp_dup_check",
            status="COMPLETED",
            delivery_result={"codes": ["KEY-ONCE"], "code_count": 1},
            raw={},
        )

        notifications = NotificationService(db, mock_tg_client)
        svc = FulfillmentService(db, mock_supplier, settings, notifications=notifications)

        # 1st fulfill
        svc.fulfill_order(order.id)
        assert len(mock_tg_client.sent_messages) == 1

        # 2nd fulfill call on the already fulfilled order
        svc.fulfill_order(order.id)
        assert len(mock_tg_client.sent_messages) == 1  # No duplicate message sent


class TestDeliveryPipelineHardening:
    def _setup(self, db, tg_id):
        prov = _make_provider(db)
        order = _make_order(db, _make_user(db, tg_id), _make_product(db, prov))
        db.commit()
        return order

    def _svc(self, db, supplier, notifications=None):
        return FulfillmentService(db, supplier, Settings(app_env="test", database_url="sqlite://", min_profit=Decimal("0")), notifications)

    def test_repeated_supplier_failure_parks_order_in_review(self, db):
        order = self._setup(db, 710001)
        supplier = MagicMock()
        supplier.create_order.return_value = SupplierOrderResult(supplier_order_id="S1", status="FAILED", delivery_result=None, raw={})
        supplier.get_order.return_value = SupplierOrderResult(supplier_order_id="S1", status="FAILED", delivery_result=None, raw={})
        svc = self._svc(db, supplier)

        svc.fulfill_order(order.id)
        db.refresh(order)
        assert order.status == OrderStatus.FULFILLMENT_PENDING.value
        svc.fulfill_order(order.id)
        svc.fulfill_order(order.id)
        db.refresh(order)
        assert order.status == OrderStatus.FULFILLMENT_REVIEW.value

    def test_failed_delivery_message_is_retried_by_job(self, db):
        from datetime import UTC, datetime, timedelta
        from app.jobs import retry_failed_order_delivery_notifications
        from app.models import NotificationDelivery

        order = self._setup(db, 710003)
        order.status = OrderStatus.FULFILLED.value
        order.delivery_result = {"codes": ["RETRY-CODE-1"], "code_count": 1}
        db.add(NotificationDelivery(
            order_id=order.id, notification_type="ORDER_COMPLETED", channel="telegram",
            recipient=str(order.user.telegram_user_id), status="FAILED", attempts=1, last_error="timeout",
            created_at=datetime.now(UTC) - timedelta(minutes=5),
        ))
        db.commit()

        tg = MockTelegramClient()
        assert retry_failed_order_delivery_notifications(db, tg) == 1
        assert "RETRY-CODE-1" in tg.sent_messages[0]["text"]
        row = db.scalar(select(NotificationDelivery).where(NotificationDelivery.order_id == order.id))
        assert row.status == "SENT"


class TestPaymentPollSelection:
    def test_only_recent_pending_sha7nawy_payments_are_polled(self, db):
        from datetime import UTC, datetime, timedelta
        from app.jobs import pending_sha7nawy_payment_ids

        prov = _make_provider(db)
        prod = _make_product(db, prov)
        ids = {}
        for n, (method, age_h) in enumerate([("vf_cash", 1), ("cryptobot", 1), ("vf_cash", 48)]):
            order = _make_order(db, _make_user(db, 720000 + n), prod, status="PAYMENT_PENDING")
            pay = db.scalar(select(Payment).where(Payment.order_id == order.id))
            pay.status = "PENDING"
            pay.wallet_method = method
            pay.created_at = datetime.now(UTC) - timedelta(hours=age_h)
            ids[(method, age_h)] = pay.id
        db.commit()

        assert pending_sha7nawy_payment_ids(db) == [ids[("vf_cash", 1)]]
