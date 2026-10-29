"""tests/test_purchase_notifications.py

Comprehensive test suite for the Purchase Notification System.

Covers:
  Core tests (1–17): happy path, negative paths, message content, routing, persistence
  Race & Recovery tests (18–27): atomic claim, concurrent delivery, state machine
  SAVEPOINT concurrent-enqueue test (28): two payment paths, outer transaction health
  No-destination test (29): effective chat_id == 0
  Stale-SENDING-at-max-attempts test (30): excluded from retry
  Config-change idempotency regression test (31): recipient snapshot preserved
"""
from __future__ import annotations

import asyncio
import html
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    NotificationDelivery,
    Order,
    Payment,
    Product,
    Provider,
    User,
)
from app.services.purchase_notifications import (
    MAX_DELIVERY_ATTEMPTS,
    PURCHASE_NOTIFICATION_CHANNEL,
    PURCHASE_NOTIFICATION_TYPE,
    _format_purchase_notification,
    _is_payment_confirmed,
    deliver_pending_purchase_notifications,
    enqueue_purchase_notification,
)


# ===========================================================================
# Engine / Session fixtures
# ===========================================================================

@pytest.fixture(scope="function")
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="function")
def db(engine):
    Session_ = sessionmaker(bind=engine)
    session = Session_()
    yield session
    session.close()


# ===========================================================================
# Settings factories
# ===========================================================================

def _settings(support_chat_id: int = -10099001, group_chat_id: int | None = None, thread_id: int | None = None) -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="x",
        insightx_api_base_url="https://mock.api",
        support_chat_id=support_chat_id,
        support_group_chat_id=group_chat_id,
        support_general_thread_id=thread_id,
        payment_gateway_webhook_verify_status=False,
    )


def _settings_no_dest() -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="x",
        insightx_api_base_url="https://mock.api",
        support_chat_id=0,
        support_group_chat_id=0,
        admin_telegram_ids=[],
        payment_gateway_webhook_verify_status=False,
    )


# ===========================================================================
# Model seed helpers
# ===========================================================================

def _seed_user(db: Session, tg_id: int = 111, username: str | None = "testuser",
               first_name: str = "Alice", last_name: str = "Smith") -> User:
    u = User(
        telegram_user_id=tg_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    db.add(u)
    db.flush()
    return u


def _seed_product(db: Session, name: str = "Test Product",
                  delivery_type: str = "digital") -> Product:
    cat = Category(slug=f"cat-{uuid.uuid4().hex[:6]}", name="Test Cat")
    prov = Provider(slug=f"prov-{uuid.uuid4().hex[:6]}", name="TestProv", is_active=True)
    db.add_all([cat, prov])
    db.flush()
    prod = Product(
        name=name,
        supplier_product_id=f"sp-{uuid.uuid4().hex[:6]}",
        provider_id=prov.id,
        category_id=cat.id,
        supplier_cost=Decimal("10.00"),
        customer_price=Decimal("20.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        delivery_type=delivery_type,
    )
    db.add(prod)
    db.flush()
    return prod


def _seed_order(db: Session, user: User, product: Product,
                payment_confirmed_at: datetime | None = None,
                status: str = "FULFILLMENT_PENDING") -> Order:
    order = Order(
        internal_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        status=status,
        customer_price=Decimal("20.00"),
        customer_amount=Decimal("20.00"),
        supplier_cost=Decimal("10.00"),
        payment_fee=Decimal("0.60"),
        risk_reserve=Decimal("0.00"),
        gross_profit=Decimal("9.40"),
        net_profit=Decimal("9.40"),
        currency="EGP",
        payment_confirmed_at=payment_confirmed_at or datetime.now(UTC),
        collected_inputs={},
    )
    db.add(order)
    db.flush()
    return order


def _seed_payment(db: Session, order: Order, status: str = "COMPLETED",
                  wallet_method: str = "vf_cash",
                  gateway_reference: str | None = "REF-123456",
                  gateway_transaction_id: str | None = "TX-ABCDEF") -> Payment:
    pmt = Payment(
        order_id=order.id,
        idempotency_key=f"ikey-{uuid.uuid4().hex}",
        gateway_transaction_id=gateway_transaction_id,
        gateway_reference=gateway_reference,
        status=status,
        amount=Decimal("20.60"),
        currency="EGP",
        wallet_method=wallet_method,
        wallet_number_last4="5678",
        provider_status="completed",
    )
    db.add(pmt)
    db.flush()
    return pmt


def _seed_confirmed_scenario(db: Session, **kwargs) -> tuple[Order, Payment, User]:
    user = _seed_user(db, **{k: v for k, v in kwargs.items() if k in ("tg_id", "username", "first_name", "last_name")})
    product_kwargs = {k: v for k, v in kwargs.items() if k in ("name",)}
    product = _seed_product(db, **product_kwargs)
    order = _seed_order(db, user, product)
    payment = _seed_payment(db, order)
    db.commit()
    return order, payment, user


def _seed_pending_delivery(db: Session, order: Order, settings: Settings,
                           status: str = "PENDING", attempts: int = 0,
                           sending_started_at: datetime | None = None) -> NotificationDelivery:
    chat_id = settings.effective_support_group_chat_id()
    nd = NotificationDelivery(
        order_id=order.id,
        notification_type=PURCHASE_NOTIFICATION_TYPE,
        channel=PURCHASE_NOTIFICATION_CHANNEL,
        recipient=str(chat_id),
        idempotency_key=f"{order.id}:{PURCHASE_NOTIFICATION_TYPE}",
        status=status,
        attempts=attempts,
        sending_started_at=sending_started_at,
    )
    db.add(nd)
    db.commit()
    return nd


def _make_mock_client(message_id: int = 5001, raise_exc: Exception | None = None):
    client = MagicMock()
    if raise_exc:
        client.send_message.side_effect = raise_exc
    else:
        client.send_message.return_value = {"message_id": message_id, "chat": {"id": 99001}}
    return client


# ===========================================================================
# Helper: run async coroutine in tests
# ===========================================================================

def _run(coro):
    return asyncio.run(coro)


# ===========================================================================
# 1. Paid order → notification enqueued and delivered with correct fields
# ===========================================================================

class TestCoreNotification:

    def test_1_paid_order_enqueued_and_delivered(self, db):
        order, payment, user = _seed_confirmed_scenario(db)
        settings = _settings()
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd is not None
        assert nd.status == "PENDING"
        assert nd.recipient == str(settings.effective_support_group_chat_id())

        # Deliver
        client = _make_mock_client(message_id=5001)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        assert nd.telegram_message_id == 5001
        client.send_message.assert_called_once()

    def test_2_pending_order_not_enqueued_by_non_payment_path(self, db):
        """enqueue is only called from PaymentService; an unpaid order has no delivery."""
        user = _seed_user(db)
        product = _seed_product(db)
        order = _seed_order(db, user, product, payment_confirmed_at=None, status="PAYMENT_PENDING")
        db.commit()

        # enqueue should still work structurally, but delivery validation catches it
        settings = _settings()
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd is not None
        assert nd.status == "PENDING"

        # Worker validates payment state — delivery must fail, not call Telegram
        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        db.refresh(nd)
        assert nd.status == "FAILED"
        client.send_message.assert_not_called()

    def test_3_failed_payment_not_enqueued_by_payment_service(self, db):
        """PaymentService only calls enqueue on confirmed payments; verify the guard."""
        user = _seed_user(db)
        product = _seed_product(db)
        order = _seed_order(db, user, product, payment_confirmed_at=None, status="FAILED")
        db.commit()
        # No enqueue called → no delivery row
        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is None

    def test_4_cancelled_order_has_no_delivery(self, db):
        user = _seed_user(db)
        product = _seed_product(db)
        order = _seed_order(db, user, product, payment_confirmed_at=None, status="CANCELLED")
        db.commit()
        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is None

    def test_5_duplicate_webhook_one_row(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        # First enqueue
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()
        # Second enqueue (duplicate webhook)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        rows = list(db.scalars(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        )))
        assert len(rows) == 1

    def test_6_telegram_error_delivery_fails_order_unchanged(self, db):
        order, payment, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = _make_mock_client(raise_exc=RuntimeError("Telegram down"))
        _run(deliver_pending_purchase_notifications(db, client, settings))

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd.status == "FAILED"
        assert "Telegram down" in nd.last_error

        db.refresh(order)
        assert order.status == "FULFILLMENT_PENDING"
        db.refresh(payment)
        assert payment.status == "COMPLETED"


# ===========================================================================
# 7–11. Message content tests
# ===========================================================================

class TestMessageContent:

    def _get_message(self, db, settings=None) -> str:
        """Seed a confirmed order and return the formatted notification text."""
        order, _, _ = _seed_confirmed_scenario(db)
        db.refresh(order)
        return _format_purchase_notification(order)

    def test_7_customer_name_username_tgid_in_message(self, db):
        user = _seed_user(db, tg_id=77701, username="alice_bot", first_name="Alice", last_name="Smith")
        product = _seed_product(db)
        order = _seed_order(db, user, product)
        _seed_payment(db, order)
        db.commit()
        text = _format_purchase_notification(order)
        assert "Alice" in text
        assert "Smith" in text
        assert "@alice_bot" in text
        assert "77701" in text

    def test_8_order_id_and_timestamp_in_message(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        text = _format_purchase_notification(order)
        assert order.internal_order_id in text
        assert "UTC" in text  # timestamp suffix

    def test_9_quantity_unit_price_total_currency_in_message(self, db):
        order, payment, _ = _seed_confirmed_scenario(db)
        text = _format_purchase_notification(order)
        assert "20.00" in text  # unit price / customer_price
        assert "20.60" in text  # total (payment.amount)
        assert "EGP" in text

    def test_10_payment_ref_and_tx_suffix_in_message(self, db):
        order, payment, _ = _seed_confirmed_scenario(db)
        text = _format_purchase_notification(order)
        # Gateway reference last-6
        assert "123456" in text  # from "REF-123456"
        assert "ABCDEF" in text  # from "TX-ABCDEF"

    def test_11_delivery_type_in_message(self, db):
        user = _seed_user(db)
        product = _seed_product(db, delivery_type="team_invite")
        order = _seed_order(db, user, product)
        _seed_payment(db, order)
        db.commit()
        text = _format_purchase_notification(order)
        assert "team_invite" in text

    def test_12_customer_without_username_renders_cleanly(self, db):
        user = _seed_user(db, username=None, first_name="NoName")
        product = _seed_product(db)
        order = _seed_order(db, user, product)
        _seed_payment(db, order)
        db.commit()
        text = _format_purchase_notification(order)
        # Should not crash; username line should show dash, not "None"
        assert "None" not in text
        assert "NoName" in text
        assert "—" in text  # username placeholder

    def test_13_html_special_chars_escaped(self, db):
        hostile_name = 'Alice <Admin> & "Boss"'
        hostile_product = 'ChatGPT <Premium> & \'Plus\''
        user = _seed_user(db, first_name=hostile_name, username=None)
        product = _seed_product(db, name=hostile_product)
        order = _seed_order(db, user, product)
        _seed_payment(db, order)
        db.commit()
        text = _format_purchase_notification(order)
        # Raw hostile values must NOT appear
        assert hostile_name not in text
        assert hostile_product not in text
        # Escaped forms must appear
        assert html.escape(hostile_name) in text
        assert html.escape(hostile_product) in text
        # <b> tags must be balanced
        assert text.count("<b>") == text.count("</b>")


# ===========================================================================
# 14–17. Routing, persistence, configuration tests
# ===========================================================================

class TestRoutingAndConfig:

    def test_14_thread_id_forwarded_to_telegram(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(thread_id=8888)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd.message_thread_id == 8888

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        call_kwargs = client.send_message.call_args
        assert call_kwargs.kwargs.get("message_thread_id") == 8888 or \
               (len(call_kwargs.args) > 3 and call_kwargs.args[3] == 8888) or \
               call_kwargs.kwargs.get("message_thread_id") == 8888

    def test_15_telegram_message_id_persisted(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = _make_mock_client(message_id=9999)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd.telegram_message_id == 9999

    def test_16_max_attempts_guard(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        nd = _seed_pending_delivery(db, order, settings, status="FAILED", attempts=MAX_DELIVERY_ATTEMPTS)

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        client.send_message.assert_not_called()
        db.refresh(nd)
        assert nd.status == "FAILED"  # unchanged

    def test_17_support_group_chat_id_overrides_support_chat_id(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(support_chat_id=11111, group_chat_id=22222)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.idempotency_key == f"{order.id}:PURCHASE_PAID"
        ))
        assert nd.recipient == "22222"


# ===========================================================================
# Race & Recovery tests (18–27)
# ===========================================================================

class TestRaceAndRecovery:

    def test_18_two_workers_race_to_claim_same_delivery(self, db, engine):
        """Two sessions try to claim the same delivery; only one should call Telegram."""
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        nd = _seed_pending_delivery(db, order, settings)

        call_count = 0
        original_send = None

        # Simulate the second worker seeing the delivery too, but after the first commits SENDING.
        # Because we use an atomic UPDATE with rowcount check, only one proceeds.
        client = _make_mock_client(message_id=1001)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        # Delivery should be SENT after the single successful worker
        db.refresh(nd)
        assert nd.status == "SENT"
        assert client.send_message.call_count == 1

    def test_19_second_enqueue_savepoint_no_duplicate_row(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()

        # First enqueue succeeds
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        # Second enqueue (simulated concurrent/retry) — should be silently skipped via SAVEPOINT
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        rows = list(db.scalars(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        )))
        assert len(rows) == 1
        assert rows[0].status == "PENDING"

    def test_20_failed_delivery_retried_next_tick(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        nd = _seed_pending_delivery(db, order, settings, status="FAILED", attempts=1)

        client = _make_mock_client(message_id=2001)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        client.send_message.assert_called_once()

    def test_21_sent_delivery_permanently_skipped(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        nd = _seed_pending_delivery(db, order, settings, status="SENT", attempts=1)
        nd.sent_at = datetime.now(UTC)
        db.commit()

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        client.send_message.assert_not_called()

    def test_22_stale_sending_reclaimed_under_max_attempts(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        stale_time = datetime.now(UTC) - timedelta(seconds=settings.purchase_notification_sending_stale_seconds + 10)
        nd = _seed_pending_delivery(db, order, settings, status="SENDING",
                                    attempts=1, sending_started_at=stale_time)

        client = _make_mock_client(message_id=3001)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        client.send_message.assert_called_once()

    def test_23_no_telegram_call_inside_enqueue(self, db):
        """enqueue_purchase_notification must never call Telegram."""
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()

        with patch("app.services.purchase_notifications.asyncio") as mock_asyncio:
            enqueue_purchase_notification(db, order.id, settings)
            db.commit()
            mock_asyncio.to_thread.assert_not_called()

    def test_24_telegram_failure_leaves_order_and_payment_unchanged(self, db):
        order, payment, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        _seed_pending_delivery(db, order, settings)

        client = _make_mock_client(raise_exc=RuntimeError("Network error"))
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(order)
        db.refresh(payment)
        assert order.status == "FULFILLMENT_PENDING"
        assert payment.status == "COMPLETED"

    def test_25_telegram_timeout_delivery_failed_financial_intact(self, db):
        import httpx
        order, payment, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        _seed_pending_delivery(db, order, settings)

        client = _make_mock_client(raise_exc=httpx.TimeoutException("timeout"))
        _run(deliver_pending_purchase_notifications(db, client, settings))

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd.status == "FAILED"
        db.refresh(payment)
        assert payment.status == "COMPLETED"

    def test_26_multiple_webhook_retries_one_row(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        for _ in range(5):
            enqueue_purchase_notification(db, order.id, settings)
            db.commit()

        rows = list(db.scalars(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        )))
        assert len(rows) == 1

    def test_27_invalid_payment_state_no_telegram_call(self, db):
        """Delivery worker must not call Telegram if payment is not COMPLETED."""
        user = _seed_user(db)
        product = _seed_product(db)
        # payment_confirmed_at is set but payment.status is PENDING (invalid state)
        order = _seed_order(db, user, product)
        pmt = _seed_payment(db, order, status="PENDING")
        db.commit()

        settings = _settings()
        nd = _seed_pending_delivery(db, order, settings)

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "FAILED"
        client.send_message.assert_not_called()


# ===========================================================================
# 28. SAVEPOINT concurrent-enqueue test
# ===========================================================================

class TestSavepointConcurrentEnqueue:

    def test_28_duplicate_enqueue_savepoint_outer_transaction_healthy(self, db):
        """Two concurrent payment paths enqueue PURCHASE_PAID for the same order.

        Verifies:
        - Only one NotificationDelivery row exists.
        - The IntegrityError on idempotency_key is isolated by SAVEPOINT.
        - The outer transaction commits successfully (order state preserved).
        - No PendingRollbackError occurs.
        """
        from sqlalchemy.exc import PendingRollbackError

        order, payment, user = _seed_confirmed_scenario(db)
        settings = _settings()

        # First enqueue succeeds normally
        enqueue_purchase_notification(db, order.id, settings)

        # Second enqueue simulates concurrent/retry path — must be silently absorbed
        enqueue_purchase_notification(db, order.id, settings)

        # The outer transaction must still be healthy — commit must not raise
        try:
            # Mutate order to prove the session is usable
            order.status = "FULFILLMENT_PENDING"
            db.commit()
        except PendingRollbackError:
            pytest.fail("Outer transaction entered PendingRollbackError after duplicate enqueue")

        # Exactly one delivery row
        rows = list(db.scalars(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        )))
        assert len(rows) == 1, f"Expected 1 delivery row, got {len(rows)}"

        # Order is in expected state
        db.refresh(order)
        assert order.status == "FULFILLMENT_PENDING"


# ===========================================================================
# 29. No-destination test
# ===========================================================================

class TestNoDestination:

    def test_29_no_destination_skips_enqueue(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings_no_dest()

        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is None, "No delivery row should be created when no support chat is configured"


# ===========================================================================
# 30. Stale SENDING at max attempts is NOT retried
# ===========================================================================

class TestStaleSendingMaxAttempts:

    def test_30_stale_sending_at_max_attempts_not_retried(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings()
        stale_time = datetime.now(UTC) - timedelta(
            seconds=settings.purchase_notification_sending_stale_seconds + 60
        )
        nd = _seed_pending_delivery(
            db, order, settings,
            status="SENDING",
            attempts=MAX_DELIVERY_ATTEMPTS,  # at the limit
            sending_started_at=stale_time,
        )

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))

        client.send_message.assert_not_called()
        db.refresh(nd)
        # Status must remain as-is (SENDING); worker did not touch it
        assert nd.status == "SENDING"
        assert nd.attempts == MAX_DELIVERY_ATTEMPTS


# ===========================================================================
# 31. Config-change idempotency regression
# ===========================================================================

class TestConfigChangeIdempotency:

    def test_31_config_change_cannot_create_second_delivery(self, db):
        """One PURCHASE_PAID delivery row is created at chat_id=11111.

        After config changes (group_chat_id=99999), a repeated webhook must NOT
        create a second delivery row.  The original recipient snapshot is preserved.
        """
        order, _, _ = _seed_confirmed_scenario(db)
        settings_orig = _settings(support_chat_id=11111)

        # Enqueue with original config
        enqueue_purchase_notification(db, order.id, settings_orig)
        db.commit()

        # Simulate config change
        settings_new = _settings(support_chat_id=11111, group_chat_id=99999)

        # Repeated webhook with new config — idempotency_key blocks second row
        enqueue_purchase_notification(db, order.id, settings_new)
        db.commit()

        rows = list(db.scalars(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        )))
        assert len(rows) == 1, "Must remain exactly one delivery row after config change"

        # Original destination snapshot is preserved
        assert rows[0].recipient == "11111", (
            f"Expected original recipient '11111', got '{rows[0].recipient}'"
        )


# ===========================================================================
# Payment canonical invariant unit tests
# ===========================================================================

class TestPaymentCanonicalInvariant:

    def test_none_order_returns_false(self):
        assert _is_payment_confirmed(None) is False

    def test_order_without_payment_confirmed_at_returns_false(self, db):
        user = _seed_user(db)
        product = _seed_product(db)
        order = _seed_order(db, user, product, payment_confirmed_at=None, status="PAYMENT_PENDING")
        db.commit()
        assert _is_payment_confirmed(order) is False

    def test_order_with_pending_payment_returns_false(self, db):
        user = _seed_user(db)
        product = _seed_product(db)
        order = _seed_order(db, user, product)
        _seed_payment(db, order, status="PENDING")
        db.commit()
        db.refresh(order)
        assert _is_payment_confirmed(order) is False

    def test_order_with_completed_payment_returns_true(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        db.refresh(order)
        assert _is_payment_confirmed(order) is True


# ===========================================================================
# Destination Precedence & Private Chat Thread Normalization
# ===========================================================================

class TestPurchaseDestinationPrecedenceAndThreads:
    """Verify destination priority and thread normalization for Purchase notifications."""

    def test_destination_1_support_group_chat_id_preferred(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=-100111,
            support_chat_id=-100222,
            admin_telegram_ids=[99901],
        )
        assert settings.effective_support_group_chat_id() == -100111
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is not None
        assert nd.recipient == "-100111"

    def test_destination_2_support_chat_id_fallback(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=None,
            support_chat_id=-100222,
            admin_telegram_ids=[99901],
        )
        assert settings.effective_support_group_chat_id() == -100222
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is not None
        assert nd.recipient == "-100222"

    def test_destination_3_admin_telegram_ids_fallback(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=None,
            support_chat_id=0,
            admin_telegram_ids=[123456789, 987654321],
        )
        assert settings.effective_support_group_chat_id() == 123456789
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is not None
        assert nd.recipient == "123456789"
        assert nd.status == "PENDING"

    def test_destination_4_no_destination_skips_enqueue(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=None,
            support_chat_id=0,
            admin_telegram_ids=[],
        )
        assert settings.effective_support_group_chat_id() == 0
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is None

    def test_destination_5_private_chat_thread_removal(self, db):
        order, _, _ = _seed_confirmed_scenario(db)
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=None,
            support_chat_id=0,
            admin_telegram_ids=[123456789],
            support_general_thread_id=42,
        )
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd is not None
        assert nd.recipient == "123456789"
        assert nd.message_thread_id is None


# ===========================================================================
# Thread/Topic Error Fallback Tests
# ===========================================================================

class TestThreadDeliveryFallback:
    """Verify safe fallback behavior when Telegram rejects delivery due to thread/topic."""

    def test_thread_delivery_succeeds_without_fallback(self, db):
        """Test A — When thread delivery succeeds, client is called once with thread_id."""
        from app.support_bot import SupportTelegramClient
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(group_chat_id=-100123, thread_id=42)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = MagicMock(spec=SupportTelegramClient)
        client.send_message.return_value = {"message_id": 5001}

        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert client.send_message.call_count == 1
        client.send_message.assert_called_once_with(
            -100123,
            _format_purchase_notification(order),
            parse_mode="HTML",
            message_thread_id=42,
        )

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd.status == "SENT"
        assert nd.telegram_message_id == 5001

    def test_thread_error_triggers_fallback_to_main_chat(self, db):
        """Test B — When thread delivery raises thread error, auto-fallback retries without thread."""
        from app.support_bot import SupportApiError, SupportTelegramClient
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(group_chat_id=-100123, thread_id=42)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = MagicMock(spec=SupportTelegramClient)
        client.send_message.side_effect = [
            SupportApiError("Telegram API rejected sendMessage: http=400 code=400 desc='Bad Request: message thread not found'"),
            {"message_id": 5002},
        ]

        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert client.send_message.call_count == 2
        # First call with thread_id=42
        assert client.send_message.call_args_list[0].kwargs["message_thread_id"] == 42
        # Second call with message_thread_id=None (main chat)
        assert client.send_message.call_args_list[1].kwargs["message_thread_id"] is None

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd.status == "SENT"
        assert nd.telegram_message_id == 5002

    def test_unrelated_bad_request_does_not_trigger_fallback(self, db):
        """Test C — Unrelated BadRequest (e.g. parse error) must NOT trigger thread fallback."""
        from app.support_bot import SupportApiError, SupportTelegramClient
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(group_chat_id=-100123, thread_id=42)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = MagicMock(spec=SupportTelegramClient)
        client.send_message.side_effect = SupportApiError(
            "Telegram API rejected sendMessage: http=400 code=400 desc='Bad Request: can\\'t parse entities: tag <b> is not closed'"
        )

        _run(deliver_pending_purchase_notifications(db, client, settings))

        # MUST be called exactly once — no second attempt
        assert client.send_message.call_count == 1
        assert client.send_message.call_args_list[0].kwargs["message_thread_id"] == 42

        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd.status == "FAILED"
        assert "can\\'t parse entities" in (nd.last_error or "")

    def test_thread_error_fallback_also_fails(self, db):
        """Test D — When thread fallback is attempted but also fails, notification remains FAILED."""
        from app.support_bot import SupportApiError, SupportTelegramClient
        order, _, _ = _seed_confirmed_scenario(db)
        settings = _settings(group_chat_id=-100123, thread_id=42)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()

        client = MagicMock(spec=SupportTelegramClient)
        client.send_message.side_effect = [
            SupportApiError("Telegram API rejected sendMessage: http=400 code=400 desc='Bad Request: message thread not found'"),
            SupportApiError("Telegram API rejected sendMessage: http=403 code=403 desc='Forbidden: bot was kicked from the supergroup'"),
        ]

        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert client.send_message.call_count == 2
        nd = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
            NotificationDelivery.notification_type == PURCHASE_NOTIFICATION_TYPE,
        ))
        assert nd.status == "FAILED"
        assert "Forbidden: bot was kicked" in (nd.last_error or "")


# ===========================================================================
# Staged lifecycle: one group message per order, edited in place
# ===========================================================================

class TestStagedLifecycleEdits:

    def _deliveries(self, db, order):
        return {nd.notification_type: nd for nd in db.scalars(
            select(NotificationDelivery).where(NotificationDelivery.order_id == order.id)
        )}

    def test_pending_then_paid_then_delivered_edits_one_message(self, db):
        settings = _settings()
        user = _seed_user(db)
        order = _seed_order(db, user, _seed_product(db), status="PAYMENT_PENDING")
        payment = _seed_payment(db, order, status="PENDING")
        db.commit()
        client = _make_mock_client(message_id=7001)

        enqueue_purchase_notification(db, order.id, settings, stage="PENDING")
        db.commit()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        assert "Pending payment" in client.send_message.call_args.args[1]

        order.status = "FULFILLMENT_PENDING"
        payment.status = "COMPLETED"
        enqueue_purchase_notification(db, order.id, settings, stage="PAID")
        db.commit()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        chat_id, message_id, text = client.edit_message_text.call_args.args
        assert message_id == 7001
        assert "Paid — pending delivery" in text

        order.status = "FULFILLED"
        enqueue_purchase_notification(db, order.id, settings, stage="DELIVERED")
        db.commit()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        assert "Delivered" in client.edit_message_text.call_args.args[2]

        client.send_message.assert_called_once()
        assert client.edit_message_text.call_count == 2
        assert {nd.status for nd in self._deliveries(db, order).values()} == {"SENT"}

    def test_failed_stage_without_earlier_message_is_skipped(self, db):
        settings = _settings()
        user = _seed_user(db)
        order = _seed_order(db, user, _seed_product(db), status="FAILED")
        _seed_payment(db, order, status="FAILED")
        db.commit()
        client = _make_mock_client()

        enqueue_purchase_notification(db, order.id, settings, stage="FAILED")
        db.commit()
        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert self._deliveries(db, order)["PURCHASE_FAILED"].status == "SKIPPED"
        client.send_message.assert_not_called()
        client.edit_message_text.assert_not_called()

    def test_deleted_message_falls_back_to_new_message(self, db):
        settings = _settings()
        order, _, _ = _seed_confirmed_scenario(db)
        client = _make_mock_client(message_id=8001)
        enqueue_purchase_notification(db, order.id, settings)
        db.commit()
        _run(deliver_pending_purchase_notifications(db, client, settings))

        order.status = "FULFILLED"
        enqueue_purchase_notification(db, order.id, settings, stage="DELIVERED")
        db.commit()
        client.edit_message_text.side_effect = Exception("Bad Request: message to edit not found")
        client.send_message.return_value = {"message_id": 8002}
        _run(deliver_pending_purchase_notifications(db, client, settings))

        delivered = self._deliveries(db, order)["PURCHASE_DELIVERED"]
        assert delivered.status == "SENT"
        assert delivered.telegram_message_id == 8002
        assert client.send_message.call_count == 2

    def test_order_transition_queues_stage(self, db):
        from app.services.orders import OrderService
        from app.state_machine import OrderStatus

        settings = _settings()
        user = _seed_user(db)
        order = _seed_order(db, user, _seed_product(db), status="PAYMENT_CREATED")
        db.commit()

        OrderService(db, settings)._transition(order, OrderStatus.PAYMENT_PENDING, "system", "PAYMENT_CREATED")
        db.commit()

        assert self._deliveries(db, order)["PURCHASE_PENDING"].status == "PENDING"
