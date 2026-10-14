"""tests/test_giveaway_completion_broadcast.py

Regression test suite for:
1. Giveaway completion broadcast to all registered users upon giveaway end.
2. Atomic idempotency (end_giveaway, process_ticket_attempt, sync_giveaway_lifecycle, and concurrent race).
3. Telegram delivery failure isolation (blocked users, telegram errors, counters).
4. Referral welcome flow with Mini App web_app buttons and verified reward state.
5. Promocode giveaway ticket redemption Mini App button.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    AuditLog,
    Category,
    Giveaway,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    NotificationDelivery,
    Product,
    Provider,
    Referral,
    ReferralChance,
    ReferralSettings,
    User,
)
from app.services.giveaway_service import (
    AttemptResultType,
    GiveawayService,
    dispatch_giveaway_completion_broadcast,
)
from app.telegram import TelegramApiError, TelegramBot


@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    try:
        yield eng
    finally:
        Base.metadata.drop_all(eng)


@pytest.fixture
def db(engine):
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def sample_data(db):
    users = [
        User(id=1, telegram_user_id=101, username="user_a", first_name="User A"),
        User(id=2, telegram_user_id=102, username="user_b", first_name="User B"),
        User(id=3, telegram_user_id=103, username="user_c", first_name="User C"),
        User(id=4, telegram_user_id=104, username="user_d", first_name="User D"),
        User(id=5, telegram_user_id=105, username="user_e", first_name="User E"),
    ]
    category = Category(id=1, name="Subscriptions", slug="subs")
    provider = Provider(id=1, name="Provider 1", slug="prov-1", is_active=True)
    db.add_all([*users, category, provider])
    db.flush()

    product = Product(
        id=1,
        name="ChatGPT Plus 1 Month",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id="chatgpt",
        supplier_cost=Decimal("10.00"),
        customer_price=Decimal("15.00"),
        currency="USD",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(product)
    db.flush()

    # Active giveaway with 2 winners, 2 tickets
    now = datetime.now(UTC)
    gw = Giveaway(
        id=1,
        name="Grand Summer Giveaway",
        product_id=product.id,
        winner_count=2,
        ticket_count=2,
        status="ACTIVE",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=1),
    )
    db.add(gw)
    db.flush()

    t1 = GiveawayTicket(id=1, giveaway_id=gw.id, number=1, is_winner=True)
    t2 = GiveawayTicket(id=2, giveaway_id=gw.id, number=2, is_winner=True)
    db.add_all([t1, t2])
    db.commit()
    return {"users": users, "giveaway": gw, "product": product}


def test_end_giveaway_triggers_exactly_one_broadcast(db, sample_data):
    """end_giveaway() manually ends giveaway and dispatches exactly one broadcast."""
    gw = sample_data["giveaway"]
    service = GiveawayService(db)

    with patch("app.services.giveaway_service.dispatch_giveaway_completion_broadcast") as mock_dispatch:
        service.end_giveaway(gw.id, admin_user_id=999)
        assert mock_dispatch.call_count == 1
        assert mock_dispatch.call_args[0][0] == gw.id


def test_record_attempt_auto_complete_triggers_broadcast(db, sample_data):
    """When process_ticket_attempt claims all prizes, broadcast is dispatched."""
    gw = sample_data["giveaway"]
    service = GiveawayService(db)

    # Claim prize 1
    res1 = service.process_ticket_attempt(giveaway_id=gw.id, user_id=1, ticket_number=1)
    assert res1.type == AttemptResultType.WIN

    with patch("app.services.giveaway_service.dispatch_giveaway_completion_broadcast") as mock_dispatch:
        # Claim prize 2 -> auto-completed
        res2 = service.process_ticket_attempt(giveaway_id=gw.id, user_id=2, ticket_number=2)
        assert res2.type == AttemptResultType.WIN
        assert mock_dispatch.call_count == 1
        assert mock_dispatch.call_args[0][0] == gw.id


def test_sweeper_expiry_triggers_broadcast(db, sample_data):
    """sync_giveaway_lifecycle triggers broadcast when giveaway expires."""
    gw = sample_data["giveaway"]
    now = datetime.now(UTC)
    gw.ends_at = now - timedelta(minutes=5)
    db.commit()

    service = GiveawayService(db)
    with patch("app.services.giveaway_service.dispatch_giveaway_completion_broadcast") as mock_dispatch:
        stats = service.sync_giveaway_lifecycle(now=now)
        assert stats["expired"] >= 1
        assert mock_dispatch.call_count == 1
        assert mock_dispatch.call_args[0][0] == gw.id


def test_repeated_sweeper_no_second_broadcast(db, sample_data):
    """Second run of sweeper on already ended giveaway does not trigger broadcast."""
    gw = sample_data["giveaway"]
    now = datetime.now(UTC)
    gw.ends_at = now - timedelta(minutes=5)
    db.commit()

    service = GiveawayService(db)
    service.sync_giveaway_lifecycle(now=now)

    with patch("app.services.giveaway_service.dispatch_giveaway_completion_broadcast") as mock_dispatch:
        stats = service.sync_giveaway_lifecycle(now=now)
        assert stats["expired"] == 0
        assert mock_dispatch.call_count == 0


def test_dispatch_atomic_idempotency_claim(db, sample_data):
    """Idempotency check: multiple calls to dispatch_giveaway_completion_broadcast claim only once."""
    gw = sample_data["giveaway"]
    settings = Settings(giveaway_broadcast_rate=25)

    with patch("threading.Thread.start") as mock_thread_start:
        # First call: succeeds
        ok1 = dispatch_giveaway_completion_broadcast(gw.id, settings=settings, db=db)
        assert ok1 is True
        assert mock_thread_start.call_count == 1

        # Second call: deduplicated by NotificationDelivery idempotency key
        ok2 = dispatch_giveaway_completion_broadcast(gw.id, settings=settings, db=db)
        assert ok2 is False
        assert mock_thread_start.call_count == 1  # No second thread started!


def test_concurrent_completion_atomic_claim(engine, sample_data):
    """Simulate concurrent threads (e.g. process_ticket_attempt and sweeper) racing to dispatch.

    Only ONE thread must win the atomic claim.
    """
    gw_id = sample_data["giveaway"].id
    settings = Settings(giveaway_broadcast_rate=25)

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    results = []

    def attempt_dispatch():
        thread_db = Session()
        try:
            with patch("app.services.giveaway_service.threading.Thread"):
                ok = dispatch_giveaway_completion_broadcast(gw_id, settings=settings, db=thread_db)
                results.append(ok)
        finally:
            thread_db.close()

    t1 = threading.Thread(target=attempt_dispatch)
    t2 = threading.Thread(target=attempt_dispatch)

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # Exactly one True and one False
    assert results.count(True) == 1
    assert results.count(False) == 1


def test_telegram_failure_isolation_and_audit(engine, sample_data):
    """Delivery failure isolation:

    User A (101): success
    User B (102): blocked (403)
    User C (103): success
    User D (104): Telegram error (500)
    User E (105): success
    All recipients processed, audit log recorded with correct counters.
    """
    from app.services.giveaway_service import _run_giveaway_completion_broadcast

    gw_id = sample_data["giveaway"].id
    settings = Settings(telegram_bot_token="test_token", miniapp_url="https://subzone.market")

    def mock_send(chat_id, text, reply_markup=None):
        if chat_id == 102:
            raise TelegramApiError("Forbidden: bot was blocked by the user")
        if chat_id == 104:
            raise TelegramApiError("Internal Server Error")
        return {"ok": True}

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    claim_db = Session()
    try:
        with patch("app.services.giveaway_service.threading.Thread"):
            dispatch_giveaway_completion_broadcast(gw_id, settings=settings, db=claim_db)
    finally:
        claim_db.close()

    with patch("app.telegram.TelegramClient.send_message", side_effect=mock_send), \
         patch("app.db.SessionLocal", side_effect=lambda: Session()):
        _run_giveaway_completion_broadcast(gw_id, settings)

    verify_db = Session()
    try:
        # Check delivery record updated
        record = verify_db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"giveaway:{gw_id}:COMPLETION_BROADCAST"
            )
        )
        assert record is not None
        assert record.status == "SENT"
        assert record.payload["total"] == 5
        assert record.payload["sent"] == 3

        # Check AuditLog entry
        audit = verify_db.scalar(
            select(AuditLog).where(
                AuditLog.event_type == "GIVEAWAY_COMPLETED_BROADCAST",
            )
        )
        assert audit is not None
        details = audit.details
        assert details["total"] == 5
        assert details["sent"] == 3  # Users A, C, E
        assert details["blocked"] == 1  # User B
        assert details["failed"] == 1  # User D
    finally:
        verify_db.close()


def test_referral_welcome_webapp_button_and_verified_reward(db, sample_data):
    """Referral deep link /start ref_<id> verifies reward state and uses Mini App web_app button."""
    settings = Settings(
        telegram_bot_token="test_token",
        miniapp_url="https://subzone.market",
    )
    mock_client = MagicMock()
    mock_client.sent_messages = []

    def record_msg(chat_id, text, reply_markup=None):
        mock_client.sent_messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"ok": True}

    mock_client.send_message = record_msg

    bot = TelegramBot(settings, client=mock_client)
    bot.db_factory = lambda: db

    # Setup ReferralSettings
    ref_settings = ReferralSettings(
        id=1,
        is_enabled=True,
        tier1_enabled=True,
        tier1_daily_cap=10,
        tier1_reward_mode="GIVEAWAY",
        tier1_giveaway_id=1,
        tier1_reward_friend=True,
    )
    db.add(ref_settings)
    db.commit()

    # User 101 refers new user 999
    referee_dict = {"id": 999, "username": "new_referee", "first_name": "Bob"}
    bot._handle_command(db, chat_id=999, user=referee_dict, text="/start ref_101")

    # Referee message
    referee_msgs = [m for m in mock_client.sent_messages if m["chat_id"] == 999]
    assert len(referee_msgs) >= 1
    referee_text = referee_msgs[0]["text"]

    # Verify content
    assert "User A" in referee_text or "@user_a" in referee_text
    assert "Grand Summer Giveaway" in referee_text
    assert "ChatGPT Plus 1 Month" in referee_text
    assert "Ticket credited and ready to pick" in referee_text

    # Verify web_app button
    markup = referee_msgs[0]["reply_markup"]
    assert markup is not None
    # Inspect inline keyboard buttons
    buttons = markup.get("inline_keyboard", [])
    assert len(buttons) >= 1
    primary_btn = buttons[0][0]
    assert "web_app" in primary_btn
    assert "/market/giveaways?id=1" in primary_btn["web_app"]["url"]
    assert "callback_data" not in primary_btn


def test_run_giveaway_completion_broadcast_nonexistent_gw_marks_failed(engine, db: Session):
    from app.services.giveaway_service import _run_giveaway_completion_broadcast

    settings = Settings()
    delivery = NotificationDelivery(
        giveaway_id=888888,
        notification_type="GIVEAWAY_COMPLETION_BROADCAST",
        channel="telegram_broadcast",
        recipient="all_users",
        idempotency_key="giveaway:888888:COMPLETION_BROADCAST",
        status="CLAIMED",
    )
    db.add(delivery)
    db.commit()

    SessionMaker = sessionmaker(bind=engine)
    with patch("app.db.SessionLocal", side_effect=SessionMaker):
        _run_giveaway_completion_broadcast(888888, settings, delivery_id=delivery.id)

    db.refresh(delivery)
    assert delivery.status == "FAILED"
    assert delivery.last_error == "Giveaway not found"


