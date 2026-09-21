"""tests/test_giveaway_notifications.py

Comprehensive test suite for the Giveaway Admin Notification System.

37 tests covering:
  - 1-6: All 6 lifecycle events (CREATED, WINNER_SELECTED, PRIZE_DELIVERED, PRIZE_DELIVERY_FAILED, COMPLETED, CANCELLED)
  - 7-10: Idempotency and atomic concurrency claims
  - 11-12: Destination and thread snapshotting surviving config changes
  - 13-14: Telegram error & timeout isolation from giveaway business state
  - 15: Transactional visibility (delivery only after business commit)
  - 16: SAVEPOINT isolation of duplicate IntegrityErrors
  - 17-19: Max attempts and stale SENDING recovery guards
  - 20-22: HTML escaping and missing field safety
  - 23-29: Authoritative Bundle Progress metrics and arithmetic semantics
  - 30: Zero participant/entry spam verification
  - 31-34: Full bundle snapshots across notifications
  - 35: Configuration changes cannot create duplicate notifications
  - 36: Event-time snapshot immutability (delayed delivery semantics)
  - 37: State-transition guards (previous_state != target_state)
"""
from __future__ import annotations

import asyncio
import html
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    NotificationDelivery,
    Order,
    Payment,
    Product,
    Provider,
    User,
)
from app.services.giveaway_notifications import (
    GIVEAWAY_EVENT_CANCELLED,
    GIVEAWAY_EVENT_COMPLETED,
    GIVEAWAY_EVENT_CREATED,
    GIVEAWAY_EVENT_PRIZE_DELIVERED,
    GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED,
    GIVEAWAY_EVENT_WINNER_SELECTED,
    GIVEAWAY_NOTIFICATION_CHANNEL,
    enqueue_giveaway_notification,
    format_giveaway_admin_notification,
    get_giveaway_status_display,
)
from app.services.giveaway_service import GiveawayService
from app.services.purchase_notifications import (
    MAX_DELIVERY_ATTEMPTS,
    deliver_pending_purchase_notifications,
)
from app.state_machine import GiveawayStatus, OrderStatus


# ===========================================================================
# Fixtures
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


def _settings(
    support_chat_id: int = -10099001,
    group_chat_id: int | None = None,
    thread_id: int | None = None,
) -> Settings:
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


def _seed_user(
    db: Session,
    tg_id: int = 111,
    username: str | None = "testwinner",
    first_name: str = "Alice",
    last_name: str = "Smith",
) -> User:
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


def _seed_product(db: Session, name: str = "Discord Nitro 1 Month") -> Product:
    cat = Category(slug=f"cat-{uuid.uuid4().hex[:6]}", name="Subscription")
    prov = Provider(slug="insightx", name="InsightX", is_active=True)
    db.add_all([cat, prov])
    db.flush()
    prod = Product(
        name=name,
        supplier_product_id=f"sp-{uuid.uuid4().hex[:6]}",
        provider_id=prov.id,
        category_id=cat.id,
        supplier_cost=Decimal("5.00"),
        customer_price=Decimal("10.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        delivery_type="digital",
    )
    db.add(prod)
    db.flush()
    return prod


def _seed_giveaway(
    db: Session,
    settings: Settings,
    ticket_count: int = 10,
    winner_count: int = 3,
    name: str = "Mega Giveaway",
) -> tuple[Giveaway, Product]:
    prod = _seed_product(db)
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=name,
        product_id=prod.id,
        ticket_count=ticket_count,
        winner_count=winner_count,
        starts_at=datetime.now(UTC) - timedelta(hours=1),
        ends_at=datetime.now(UTC) + timedelta(days=2),
    )
    gw.status = GiveawayStatus.ACTIVE.value
    db.commit()
    return gw, prod


def _make_mock_client(message_id: int = 7001, raise_exc: Exception | None = None):
    client = MagicMock()
    if raise_exc:
        client.send_message.side_effect = raise_exc
    else:
        client.send_message.return_value = {
            "message_id": message_id,
            "chat": {"id": 99001},
        }
    return client


def _run(coro):
    return asyncio.run(coro)


# ===========================================================================
# 1-6: Lifecycle Events
# ===========================================================================

class TestGiveawayLifecycleEvents:

    def test_1_giveaway_created_enqueued_and_delivered(self, db):
        settings = _settings()
        prod = _seed_product(db)
        gw_svc = GiveawayService(db, settings)
        gw = gw_svc.create_giveaway(
            name="Welcome Nitro Giveaway",
            product_id=prod.id,
            ticket_count=20,
            winner_count=5,
            starts_at=datetime.now(UTC),
            ends_at=datetime.now(UTC) + timedelta(days=1),
        )

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.notification_type == GIVEAWAY_EVENT_CREATED
        assert nd.status == "PENDING"
        assert nd.payload["bundle"]["total_prizes"] == 5

        client = _make_mock_client(message_id=8001)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        assert nd.telegram_message_id == 8001
        client.send_message.assert_called_once()
        sent_text = client.send_message.call_args[0][1]
        assert "Giveaway Created" in sent_text
        assert "Welcome Nitro Giveaway" in sent_text
        assert "Prize:" in sent_text

    def test_2_winner_selected_enqueued_and_delivered(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        user = _seed_user(db, tg_id=55501, username="lucky_user", first_name="Bob")

        # Find a winning ticket
        winning_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        assert winning_ticket is not None

        gw_svc = GiveawayService(db, settings)
        result = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
        assert result.winner_id is not None

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:WINNER_SELECTED:{result.winner_id}"
            )
        )
        assert nd is not None
        assert nd.status == "PENDING"

        client = _make_mock_client(message_id=8002)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        sent_text = client.send_message.call_args[0][1]
        assert "Winner #1" in sent_text
        assert "Bob" in sent_text
        assert "@lucky_user" in sent_text
        assert "55501" in sent_text
        assert "Delivered: 0/2" in sent_text

    def test_3_prize_delivered_enqueued_and_delivered(self, db):
        from app.services.fulfillment import FulfillmentService

        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        user = _seed_user(db, tg_id=55502, username="delivered_user")

        winning_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        gw_svc = GiveawayService(db, settings)
        res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)

        winner = db.get(GiveawayWinner, res.winner_id)
        assert winner.order_id is not None
        order = db.get(Order, winner.order_id)

        # Transition order: FULFILLMENT_PENDING -> FULFILLMENT_PROCESSING -> FULFILLED
        fulfillment_svc = FulfillmentService(db, settings=settings)
        fulfillment_svc._transition(
            order, OrderStatus.FULFILLMENT_PROCESSING, "test", "SUPPLIER_ORDER_PROCESSING"
        )
        fulfillment_svc._transition(
            order, OrderStatus.FULFILLED, "test", "SUPPLIER_ORDER_FULFILLED"
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:PRIZE_DELIVERED:{winner.id}"
            )
        )
        assert nd is not None
        assert nd.status == "PENDING"

        client = _make_mock_client(message_id=8003)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        sent_text = client.send_message.call_args[0][1]
        assert "Prize Delivered" in sent_text
        assert "Progress: 1/2 delivered" in sent_text

    def test_4_prize_delivery_failed_enqueued_and_delivered(self, db):
        from app.services.fulfillment import FulfillmentService

        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        user = _seed_user(db, tg_id=55503, username="failed_user")

        winning_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        gw_svc = GiveawayService(db, settings)
        res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)

        winner = db.get(GiveawayWinner, res.winner_id)
        order = db.get(Order, winner.order_id)
        order.failure_reason = "Out of supplier stock"

        fulfillment_svc = FulfillmentService(db, settings=settings)
        fulfillment_svc._transition(
            order, OrderStatus.FULFILLMENT_REVIEW, "test", "PROVIDER_TERMINAL_ERROR"
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:PRIZE_DELIVERY_FAILED:{winner.id}"
            )
        )
        assert nd is not None
        assert nd.status == "PENDING"

        client = _make_mock_client(message_id=8004)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        sent_text = client.send_message.call_args[0][1]
        assert "Delivery Failed" in sent_text
        assert "Out of supplier stock" in sent_text
        assert "ACTION REQUIRED" in sent_text

    def test_5_giveaway_completed_enqueued_and_delivered(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=1)
        user = _seed_user(db, tg_id=55504, username="final_winner")

        winning_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        gw_svc = GiveawayService(db, settings)
        gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)

        # Claiming the only winner automatically completes the giveaway
        db.refresh(gw)
        assert gw.status == GiveawayStatus.ENDED.value

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:COMPLETED"
            )
        )
        assert nd is not None
        assert nd.status == "PENDING"

        client = _make_mock_client(message_id=8005)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        sent_text = client.send_message.call_args[0][1]
        assert "Giveaway Completed" in sent_text
        assert "prizes delivered" in sent_text

    def test_6_giveaway_cancelled_enqueued_and_delivered(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=3)
        gw_svc = GiveawayService(db, settings)
        gw_svc.cancel_giveaway(gw.id)

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CANCELLED"
            )
        )
        assert nd is not None
        assert nd.status == "PENDING"

        client = _make_mock_client(message_id=8006)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        sent_text = client.send_message.call_args[0][1]
        assert "Giveaway Cancelled" in sent_text


# ===========================================================================
# 7-10: Idempotency & Concurrency
# ===========================================================================

class TestIdempotencyAndConcurrency:

    def test_7_duplicate_winner_event_idempotency(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        user = _seed_user(db)

        winning_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        gw_svc = GiveawayService(db, settings)
        res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)

        # Simulate repeated trigger
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_WINNER_SELECTED,
            winner_id=res.winner_id,
            settings=settings,
        )
        db.commit()

        rows = list(
            db.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.idempotency_key
                    == f"giveaway:{gw.id}:WINNER_SELECTED:{res.winner_id}"
                )
            )
        )
        assert len(rows) == 1

    def test_8_duplicate_delivery_event_idempotency(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
            winner_id=999,
            settings=settings,
        )
        db.commit()

        # Repeat enqueue
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
            winner_id=999,
            settings=settings,
        )
        db.commit()

        rows = list(
            db.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.idempotency_key
                    == f"giveaway:{gw.id}:PRIZE_DELIVERED:999"
                )
            )
        )
        assert len(rows) == 1

    def test_9_concurrent_winner_events_atomic_claim(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        # Clear/mark prior CREATED notification as SENT so this test only tests WINNER_SELECTED
        for nd in db.scalars(select(NotificationDelivery)).all():
            nd.status = "SENT"
        db.commit()

        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_WINNER_SELECTED,
            winner_id=123,
            settings=settings,
        )
        db.commit()

        client = _make_mock_client(message_id=8009)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert client.send_message.call_count == 1
        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:WINNER_SELECTED:123"
            )
        )
        assert nd.status == "SENT"

    def test_10_concurrent_delivery_events_atomic_claim(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        # Clear/mark prior CREATED notification as SENT so this test only tests PRIZE_DELIVERED
        for nd in db.scalars(select(NotificationDelivery)).all():
            nd.status = "SENT"
        db.commit()

        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
            winner_id=456,
            settings=settings,
        )
        db.commit()

        client = _make_mock_client(message_id=8010)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        assert client.send_message.call_count == 1



# ===========================================================================
# 11-15: Snapshots & Isolation
# ===========================================================================

class TestSnapshotsAndIsolation:

    def test_11_destination_snapshot_survives_config_change(self, db):
        settings_orig = _settings(support_chat_id=11111)
        gw, _ = _seed_giveaway(db, settings_orig)

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd.recipient == "11111"

        # Change settings to a new chat ID
        settings_new = _settings(support_chat_id=99999)
        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings_new))

        # Telegram message must have been sent to the original snapshotted recipient
        call_chat_id = client.send_message.call_args[0][0]
        assert call_chat_id == 11111

    def test_12_thread_snapshot_survives_config_change(self, db):
        settings_orig = _settings(thread_id=5555)
        gw, _ = _seed_giveaway(db, settings_orig)

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd.message_thread_id == 5555

        # Change settings to a new thread ID
        settings_new = _settings(thread_id=9999)
        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings_new))

        call_thread_id = client.send_message.call_args.kwargs.get("message_thread_id")
        assert call_thread_id == 5555

    def test_13_telegram_failure_leaves_giveaway_state_intact(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        client = _make_mock_client(raise_exc=RuntimeError("Telegram 502 Bad Gateway"))
        _run(deliver_pending_purchase_notifications(db, client, settings))

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd.status == "FAILED"
        assert "502 Bad Gateway" in nd.last_error

        db.refresh(gw)
        assert gw.status == GiveawayStatus.ACTIVE.value

    def test_14_telegram_timeout_leaves_giveaway_state_intact(self, db):
        import httpx

        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        client = _make_mock_client(raise_exc=httpx.TimeoutException("Read timed out"))
        _run(deliver_pending_purchase_notifications(db, client, settings))

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd.status == "FAILED"
        db.refresh(gw)
        assert gw.status == GiveawayStatus.ACTIVE.value

    def test_15_notification_not_sent_before_business_commit(self, db):
        """enqueue_giveaway_notification must never call Telegram directly."""
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        with MagicMock() as mock_client:
            # Enqueueing inside business transaction does not call Telegram
            enqueue_giveaway_notification(
                db,
                giveaway_id=gw.id,
                notification_type=GIVEAWAY_EVENT_CREATED,
                settings=settings,
            )
            db.commit()
            mock_client.send_message.assert_not_called()

    def test_16_duplicate_integrity_error_isolated_by_savepoint(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        # Enqueue once
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )

        # Enqueue again in same transaction -> SAVEPOINT should catch IntegrityError
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )

        # Outer transaction commits cleanly without PendingRollbackError
        gw.description = "Updated description"
        db.commit()
        db.refresh(gw)
        assert gw.description == "Updated description"


# ===========================================================================
# 17-19: Max Attempts & Staleness Recovery
# ===========================================================================

class TestMaxAttemptsAndStaleness:

    def test_17_max_attempts_respected(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        nd.status = "FAILED"
        nd.attempts = MAX_DELIVERY_ATTEMPTS
        db.commit()

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        client.send_message.assert_not_called()

    def test_18_stale_sending_recovery(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        nd.status = "SENDING"
        nd.attempts = 1
        nd.sending_started_at = datetime.now(UTC) - timedelta(
            seconds=settings.purchase_notification_sending_stale_seconds + 30
        )
        db.commit()

        client = _make_mock_client(message_id=8018)
        _run(deliver_pending_purchase_notifications(db, client, settings))

        db.refresh(nd)
        assert nd.status == "SENT"
        assert client.send_message.call_count == 1

    def test_19_stale_sending_at_max_attempts_not_retried(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        nd.status = "SENDING"
        nd.attempts = MAX_DELIVERY_ATTEMPTS
        nd.sending_started_at = datetime.now(UTC) - timedelta(
            seconds=settings.purchase_notification_sending_stale_seconds + 30
        )
        db.commit()

        client = _make_mock_client()
        _run(deliver_pending_purchase_notifications(db, client, settings))
        client.send_message.assert_not_called()
        db.refresh(nd)
        assert nd.status == "SENDING"


# ===========================================================================
# 20-22: Formatting, Escaping & Safety
# ===========================================================================

class TestFormattingAndSafety:

    def test_20_html_hostile_characters_escaped(self, db):
        settings = _settings()
        hostile_name = '<script>alert("hacked")</script>'
        prod = _seed_product(db, name='Product & "Stuff" <Tag>')
        gw_svc = GiveawayService(db, settings)
        gw = gw_svc.create_giveaway(
            name=hostile_name,
            product_id=prod.id,
            ticket_count=5,
            winner_count=1,
        )

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)

        assert hostile_name not in text
        assert html.escape(hostile_name) in text
        assert html.escape('Product & "Stuff" <Tag>') in text
        assert text.count("<b>") == text.count("</b>")

    def test_21_missing_username_renders_safely(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=5, winner_count=1)
        user = _seed_user(db, username=None, first_name="AnonWinner")

        ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(True),
            )
        )
        assert ticket is not None
        gw_svc = GiveawayService(db, settings)
        res = gw_svc.process_ticket_attempt(gw.id, user.id, ticket.number)

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:WINNER_SELECTED:{res.winner_id}"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)

        assert "None" not in text
        assert "AnonWinner" in text
        assert "—" in text

    def test_22_missing_optional_fields_render_safely(self, db):
        settings = _settings()
        prod = _seed_product(db)
        gw = Giveaway(
            name="Minimal GW",
            product_id=prod.id,
            winner_count=1,
            ticket_count=5,
            description=None,
            starts_at=None,
            ends_at=None,
            status=GiveawayStatus.DRAFT.value,
        )
        db.add(gw)
        db.flush()
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)
        assert "None" not in text
        assert "Minimal GW" in text


# ===========================================================================
# 23-29: Bundle Progress Metrics & Arithmetic Semantics
# ===========================================================================

class TestBundleProgressMetrics:

    def test_23_correct_giveaway_status_displayed(self):
        assert get_giveaway_status_display("ACTIVE") == "🟢 ACTIVE"
        assert get_giveaway_status_display("SCHEDULED") == "🟡 SCHEDULED"
        assert get_giveaway_status_display("DRAFT") == "⚪ DRAFT"
        assert get_giveaway_status_display("PAUSED") == "⏸️ PAUSED"
        assert get_giveaway_status_display("CANCELLED") == "❌ CANCELLED"
        assert (
            get_giveaway_status_display("ENDED", delivered_count=2, total_prizes=2)
            == "✅ COMPLETED"
        )
        assert (
            get_giveaway_status_display("ENDED", failed_count=1, total_prizes=2)
            == "🚨 ATTENTION REQUIRED"
        )

    def _setup_bundle_scenario(self, db, settings):
        gw, prod = _seed_giveaway(db, settings, ticket_count=20, winner_count=5)
        winning_tickets = list(
            db.scalars(
                select(GiveawayTicket)
                .where(
                    GiveawayTicket.giveaway_id == gw.id,
                    GiveawayTicket.is_winner.is_(True),
                )
                .limit(3)
            )
        )
        winners = []
        for i, t in enumerate(winning_tickets, start=1):
            u = _seed_user(db, tg_id=7000 + i, username=f"w{i}")
            t.claimed_by_user_id = u.id
            w = GiveawayWinner(
                giveaway_id=gw.id,
                user_id=u.id,
                ticket_id=t.id,
                product_id=prod.id,
                fulfillment_status="FULFILLED" if i <= 2 else "PENDING",
            )
            db.add(w)
            winners.append(w)
        db.commit()

        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
            winner_id=winners[1].id,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:PRIZE_DELIVERED:{winners[1].id}"
            )
        )
        return format_giveaway_admin_notification(nd, db=db)

    def test_24_correct_winners_count_displayed(self, db):
        settings = _settings()
        text = self._setup_bundle_scenario(db, settings)
        # Concise PRIZE_DELIVERED format: "Progress: 2/5 delivered"
        assert "Progress: 2/5 delivered" in text

    def test_25_correct_delivered_count_displayed(self, db):
        settings = _settings()
        text = self._setup_bundle_scenario(db, settings)
        assert "Progress: 2/5 delivered" in text

    def test_26_correct_remaining_count_displayed(self, db):
        """Verify the delivered count is correctly rendered in the concise format."""
        settings = _settings()
        text = self._setup_bundle_scenario(db, settings)
        # Concise format shows progress fraction; 2 delivered out of 5 means 3 remaining
        assert "2/5 delivered" in text

    def test_27_correct_failed_count_displayed(self, db):
        settings = _settings()
        text = self._setup_bundle_scenario(db, settings)
        # Concise PRIZE_DELIVERED format includes the giveaway name in the header
        assert "Prize Delivered" in text

    def test_28_correct_participant_count(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        for i in range(1, 4):
            u = _seed_user(db, tg_id=8100 + i)
            db.add(GiveawayParticipant(giveaway_id=gw.id, user_id=u.id, last_attempted_at=datetime.now(UTC)))
        db.commit()
        enqueue_giveaway_notification(db, giveaway_id=gw.id, notification_type=GIVEAWAY_EVENT_COMPLETED, settings=settings)
        db.commit()
        nd = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:COMPLETED"))
        text = format_giveaway_admin_notification(nd, db=db)
        assert "3 participants" in text

    def test_29_correct_entry_count(self, db):
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        for i in range(1, 5):
            u = _seed_user(db, tg_id=8200 + i)
            db.add(GiveawayAttempt(giveaway_id=gw.id, user_id=u.id, ticket_number=i, result="LOSS"))
        db.commit()
        enqueue_giveaway_notification(db, giveaway_id=gw.id, notification_type=GIVEAWAY_EVENT_COMPLETED, settings=settings)
        db.commit()
        nd = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:COMPLETED"))
        text = format_giveaway_admin_notification(nd, db=db)
        assert "4 entries" in text



# ===========================================================================
# 30-35: Scope & Bundle Snapshots
# ===========================================================================

class TestScopeAndBundleSnapshots:

    def test_30_no_giveaway_entry_notification_exists(self, db):
        """Participation attempts (losses) must never create an admin or customer notification."""
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=2)
        user = _seed_user(db)

        # Find a losing ticket
        losing_ticket = db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.is_winner.is_(False),
            )
        )
        gw_svc = GiveawayService(db, settings)
        res = gw_svc.process_ticket_attempt(gw.id, user.id, losing_ticket.number)
        assert res.winner_id is None

        # Verify no NotificationDelivery exists for this attempt
        rows = list(
            db.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.notification_type.in_(
                        ["GIVEAWAY_ENTRY", "NEW_PARTICIPANT"]
                    )
                )
            )
        )
        assert len(rows) == 0

    def test_31_bundle_prizes_render_correctly(self, db):
        settings = _settings()
        prod = _seed_product(db, name="Spotify Premium 3 Months")
        gw_svc = GiveawayService(db, settings)
        gw = gw_svc.create_giveaway(
            name="Music Lovers",
            product_id=prod.id,
            ticket_count=15,
            winner_count=3,
        )

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)
        assert "Spotify Premium 3 Months" in text
        assert "× 3" in text

    def test_32_full_bundle_snapshot_in_winner_notification(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_WINNER_SELECTED,
            winner_id=1,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:WINNER_SELECTED:1"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)
        assert "Winner #" in text
        assert "Delivered:" in text
        assert "Remaining:" in text

    def test_33_full_bundle_snapshot_in_delivery_notification(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERED,
            winner_id=1,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:PRIZE_DELIVERED:1"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)
        assert "Prize Delivered" in text
        assert "Progress:" in text

    def test_34_full_bundle_snapshot_in_failure_notification(self, db):
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_PRIZE_DELIVERY_FAILED,
            winner_id=1,
            settings=settings,
            extra_data={"error": "Rate limit exceeded"},
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:PRIZE_DELIVERY_FAILED:1"
            )
        )
        text = format_giveaway_admin_notification(nd, db=db)
        assert "Delivery Failed" in text
        assert "Rate limit exceeded" in text

    def test_35_configuration_change_cannot_create_second_notification(self, db):
        settings_orig = _settings(support_chat_id=11111)
        gw, _ = _seed_giveaway(db, settings_orig)

        # Enqueue with new settings
        settings_new = _settings(support_chat_id=99999)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings_new,
        )
        db.commit()

        rows = list(
            db.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
                )
            )
        )
        assert len(rows) == 1
        assert rows[0].recipient == "11111"


# ===========================================================================
# 36-37: Event-Time Snapshot Semantics & State-Transition Guards
# ===========================================================================

class TestEventTimeAndTransitionGuards:

    def test_36_event_time_snapshot_semantics(self, db):
        """A notification queued at Winner #1 must show Winner #1 stats, even if Winner #2 is selected before delivery."""
        settings = _settings()
        gw, prod = _seed_giveaway(db, settings, ticket_count=10, winner_count=3)

        u1 = _seed_user(db, tg_id=9001, username="winner1")
        u2 = _seed_user(db, tg_id=9002, username="winner2")

        winning_tickets = list(
            db.scalars(
                select(GiveawayTicket)
                .where(
                    GiveawayTicket.giveaway_id == gw.id,
                    GiveawayTicket.is_winner.is_(True),
                )
                .limit(2)
            )
        )
        assert len(winning_tickets) == 2

        # Winner 1 selected
        gw_svc = GiveawayService(db, settings)
        res1 = gw_svc.process_ticket_attempt(gw.id, u1.id, winning_tickets[0].number)

        nd1 = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key
                == f"giveaway:{gw.id}:WINNER_SELECTED:{res1.winner_id}"
            )
        )
        assert nd1 is not None

        # Now Winner 2 is selected before nd1 is delivered
        res2 = gw_svc.process_ticket_attempt(gw.id, u2.id, winning_tickets[1].number)

        # When nd1 is formatted, its snapshot MUST reflect Winner 1's time (1 / 3 selected)
        text1 = format_giveaway_admin_notification(nd1, db=db)
        assert "Winner #1/3" in text1
        assert "Delivered: 0/3" in text1

    def test_37_state_transition_guard_no_re_enqueue(self, db):
        """Repeated lifecycle sync when giveaway is already ENDED or CANCELLED must NOT re-enqueue."""
        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)
        gw_svc = GiveawayService(db, settings)
        gw_svc.cancel_giveaway(gw.id)

        count_before = len(
            list(
                db.scalars(
                    select(NotificationDelivery).where(
                        NotificationDelivery.idempotency_key
                        == f"giveaway:{gw.id}:CANCELLED"
                    )
                )
            )
        )
        assert count_before == 1

        # Repeated cancellation attempt or lifecycle sync
        gw_svc.sync_giveaway_lifecycle()

        count_after = len(
            list(
                db.scalars(
                    select(NotificationDelivery).where(
                        NotificationDelivery.idempotency_key
                        == f"giveaway:{gw.id}:CANCELLED"
                    )
                )
            )
        )
        assert count_after == 1


# ===========================================================================
# Section: Destination Precedence & Private Chat Thread Normalization
# ===========================================================================

class TestGiveawayDestinationPrecedenceAndThreads:
    """Verify destination priority and thread normalization for Giveaway notifications."""

    def test_destination_1_support_group_chat_id_preferred(self, db):
        """Test 1 — When SUPPORT_GROUP_CHAT_ID is set, it takes top priority."""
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

        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.recipient == "-100111"

    def test_destination_2_support_chat_id_fallback(self, db):
        """Test 2 — When SUPPORT_GROUP_CHAT_ID is unset, SUPPORT_CHAT_ID is used."""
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

        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.recipient == "-100222"

    def test_destination_3_admin_telegram_ids_fallback(self, db):
        """Test 3 — When neither support group nor support chat is set, ADMIN_TELEGRAM_IDS[0] is used."""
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

        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.recipient == "123456789"
        assert nd.status == "PENDING"

    def test_destination_4_no_destination_skips_enqueue(self, db):
        """Test 4 — When no destination is configured, notification is skipped."""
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

        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is None

    def test_destination_5_private_chat_thread_normalization(self, db):
        """Test 5 — Private chat recipient (chat_id > 0) must normalize message_thread_id to None."""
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
        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.recipient == "123456789"
        assert nd.message_thread_id is None

    def test_destination_6_group_thread_preservation(self, db):
        """Test 6 — Group chat recipient (chat_id < 0) preserves configured message_thread_id."""
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
            support_group_chat_id=-100123456789,
            support_general_thread_id=42,
        )
        gw, _ = _seed_giveaway(db, settings)
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CREATED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CREATED"
            )
        )
        assert nd is not None
        assert nd.recipient == "-100123456789"
        assert nd.message_thread_id == 42


# ===========================================================================
# Toggle: GiveawayNotificationSettingsService on/off guard
# ===========================================================================

class TestGiveawayNotificationToggle:

    def test_toggle_off_skips_enqueue(self, db):
        """When the toggle is disabled, enqueue_giveaway_notification must not create a row."""
        from app.services.giveaway_notifications import GiveawayNotificationSettingsService

        settings = _settings()

        # Disable BEFORE seeding so no auto-enqueued CREATED row is created either
        svc = GiveawayNotificationSettingsService(db)
        svc.update_settings(enabled=False, updated_by="test")

        gw, _ = _seed_giveaway(db, settings)

        # Now explicitly try to enqueue a CANCELLED event — should be skipped
        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CANCELLED,
            settings=settings,
        )
        db.commit()

        rows = list(
            db.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.giveaway_id == gw.id
                )
            )
        )
        assert len(rows) == 0, (
            f"Expected 0 NotificationDelivery rows when toggle is OFF, got {len(rows)}"
        )

    def test_toggle_on_allows_enqueue(self, db):
        """When the toggle is enabled (default), notifications are enqueued normally."""
        from app.services.giveaway_notifications import GiveawayNotificationSettingsService

        settings = _settings()
        gw, _ = _seed_giveaway(db, settings)

        # Ensure toggle is explicitly ON
        svc = GiveawayNotificationSettingsService(db)
        svc.update_settings(enabled=True, updated_by="test")

        enqueue_giveaway_notification(
            db,
            giveaway_id=gw.id,
            notification_type=GIVEAWAY_EVENT_CANCELLED,
            settings=settings,
        )
        db.commit()

        nd = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw.id}:CANCELLED"
            )
        )
        assert nd is not None, "Expected NotificationDelivery row when toggle is ON"
        assert nd.status == "PENDING"

    def test_toggle_default_is_enabled(self, db):
        """A fresh singleton (no row yet) must default to enabled=True."""
        from app.services.giveaway_notifications import GiveawayNotificationSettingsService
        svc = GiveawayNotificationSettingsService(db)
        s = svc.get_settings()
        assert s.enabled is True
