"""tests/test_giveaway_winner_broadcast.py

Tests for Giveaway Winner Automatic Broadcast System (Mass DM to all bot users).
Covers:
  1. Broadcast message delivery to all registered bot users upon winning ticket pick.
  2. Broadcast message content formatting (winner name/username HTML escaped, ticket #, prize name, campaign progress, remaining prizes, status).
  3. Inline keyboard CTA: 'Enter Giveaway' when active, 'Visit Store' when completed.
  4. Opt-out: giveaway with auto_broadcast_winners=False skips mass DM completely.
  5. Error isolation: handles TelegramApiError (e.g. blocked bot) gracefully and audits sent/failed counts.
  6. Non-blocking dispatch called when ticket pick results in WIN.
"""
from __future__ import annotations

import html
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
    Product,
    Provider,
    User,
)
from app.services.giveaway_service import AttemptResultType, GiveawayService
from app.telegram import TelegramApiError, TelegramBot


@pytest.fixture
def test_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def test_db(test_engine):
    Session = sessionmaker(bind=test_engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def sample_catalog(test_db):
    user1 = User(id=1, telegram_user_id=1001, username="winner_alice", first_name="Alice", last_name="Smith")
    user2 = User(id=2, telegram_user_id=1002, username="user_bob", first_name="Bob")
    user3 = User(id=3, telegram_user_id=1003, username="user_charlie", first_name="Charlie")
    
    category = Category(id=1, name="AI Subscriptions", slug="ai-subs")
    provider = Provider(id=1, name="DirectProvider", slug="direct_prov", is_active=True)
    test_db.add_all([user1, user2, user3, category, provider])
    test_db.flush()

    product = Product(
        id=1,
        name="ChatGPT Plus 1 Month",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id="chatgpt_1m",
        supplier_cost=Decimal("15.00"),
        customer_price=Decimal("20.00"),
        currency="USD",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()
    return {"user1": user1, "user2": user2, "user3": user3, "product": product}


def _create_mock_bot(test_engine, mock_client=None):
    if mock_client is None:
        mock_client = MagicMock()
    settings = Settings(
        DATABASE_URL="sqlite://",
        TELEGRAM_BOT_TOKEN="123456:ABC-DEF",
    )
    bot = TelegramBot(settings, mock_client)
    # Configure db_factory to return a session on the shared test engine
    SessionLocal = sessionmaker(bind=test_engine, expire_on_commit=False)
    bot.db_factory = SessionLocal
    return bot, mock_client


def test_winner_broadcast_delivered_to_all_users_when_active(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Summer Nitro Giveaway",
        product_id=sample_catalog["product"].id,
        ticket_count=10,
        winner_count=2,
        auto_broadcast_winners=True,
    )
    gw.status = "ACTIVE"
    test_db.commit()

    # Record winner 1
    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )
    assert winner_ticket is not None
    winner_rec = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=sample_catalog["user1"].id,
        ticket_id=winner_ticket.id,
        fulfillment_status="COMPLETED",
    )
    test_db.add(winner_rec)
    test_db.commit()

    # Run broadcast synchronously for testing
    with patch("time.sleep"):  # skip sleep delay during tests
        bot._run_giveaway_winner_broadcast(gw.id, sample_catalog["user1"].id, winner_ticket.number)

    # 3 users have telegram_user_id (1001, 1002, 1003)
    assert mock_client.send_message.call_count == 3
    called_chat_ids = [call[0][0] for call in mock_client.send_message.call_args_list]
    assert set(called_chat_ids) == {1001, 1002, 1003}

    # Inspect message text and buttons
    first_call_args = mock_client.send_message.call_args_list[0]
    sent_text = first_call_args[0][1]
    sent_markup = first_call_args[1].get("reply_markup") or first_call_args[0][2]

    assert "GIVEAWAY WINNER ANNOUNCEMENT!" in sent_text
    assert "Alice Smith (@winner_alice)" in sent_text
    assert f"#{winner_ticket.number:02d}" in sent_text
    assert "ChatGPT Plus 1 Month" in sent_text
    assert "Prizes Claimed:</b> 1 / 2" in sent_text
    assert "<b>1</b> prize still up for grabs!" in sent_text
    assert "🟢 <b>ACTIVE</b>" in sent_text

    # Keyboard has enter giveaway button
    assert sent_markup is not None
    keyboard_buttons = sent_markup.get("inline_keyboard", [])
    assert any("giveaway:" in btn.get("callback_data", "") for row in keyboard_buttons for btn in row)

    # Verify audit log was saved
    audit = test_db.scalar(
        select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_WINNER_BROADCAST")
    )
    assert audit is not None
    assert audit.details["total"] == 3
    assert audit.details["sent"] == 3
    assert audit.details["failed"] == 0


def test_winner_broadcast_completed_state_formatting(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Final Grand Draw",
        product_id=sample_catalog["product"].id,
        ticket_count=10,
        winner_count=1,
        auto_broadcast_winners=True,
    )
    gw.status = "ACTIVE"
    test_db.commit()

    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )
    # Claim the only prize -> campaign is completed
    winner_rec = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=sample_catalog["user1"].id,
        ticket_id=winner_ticket.id,
        fulfillment_status="COMPLETED",
    )
    test_db.add(winner_rec)
    test_db.commit()

    with patch("time.sleep"):
        bot._run_giveaway_winner_broadcast(gw.id, sample_catalog["user1"].id, winner_ticket.number)

    assert mock_client.send_message.call_count == 3
    first_call_args = mock_client.send_message.call_args_list[0]
    sent_text = first_call_args[0][1]
    sent_markup = first_call_args[1].get("reply_markup") or first_call_args[0][2]

    assert "🏁 <b>COMPLETED</b>" in sent_text
    assert "0 prizes left (All claimed!)" in sent_text
    assert "Stay tuned for the next giveaway!" in sent_text

    # CTA button should direct to store
    keyboard_buttons = sent_markup.get("inline_keyboard", [])
    assert any(btn.get("callback_data") == "store" for row in keyboard_buttons for btn in row)


def test_winner_broadcast_custom_winner_message_giveaway(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Secret Code Giveaway",
        prize_type="CUSTOM_MESSAGE",
        winner_message="Use promo code <WINNER2026> for 100% off!",
        ticket_count=10,
        winner_count=1,
        auto_broadcast_winners=True,
    )
    gw.status = "ACTIVE"
    test_db.commit()

    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )
    winner_rec = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=sample_catalog["user2"].id,
        ticket_id=winner_ticket.id,
        fulfillment_status="DELIVERED",
    )
    test_db.add(winner_rec)
    test_db.commit()

    with patch("time.sleep"):
        bot._run_giveaway_winner_broadcast(gw.id, sample_catalog["user2"].id, winner_ticket.number)

    first_call_args = mock_client.send_message.call_args_list[0]
    sent_text = first_call_args[0][1]

    # For custom winner message giveaways, the secret message is not broadcasted publicly to everyone,
    # but the giveaway name is used as the prize name
    assert "Secret Code Giveaway" in sent_text
    assert "Bob (@user_bob)" in sent_text
    assert "<WINNER2026>" not in sent_text  # Secret message remains confidential to winner!


def test_winner_broadcast_skipped_when_disabled(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Private Internal Draw",
        product_id=sample_catalog["product"].id,
        ticket_count=10,
        winner_count=1,
        auto_broadcast_winners=False,  # Disabled
    )
    gw.status = "ACTIVE"
    test_db.commit()

    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )
    test_db.add(GiveawayWinner(
        giveaway_id=gw.id,
        user_id=sample_catalog["user1"].id,
        ticket_id=winner_ticket.id,
        fulfillment_status="COMPLETED",
    ))
    test_db.commit()

    bot._run_giveaway_winner_broadcast(gw.id, sample_catalog["user1"].id, winner_ticket.number)

    # ZERO messages should be sent
    assert mock_client.send_message.call_count == 0


def test_winner_broadcast_resilience_to_telegram_errors(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Resilience Test",
        product_id=sample_catalog["product"].id,
        ticket_count=10,
        winner_count=1,
        auto_broadcast_winners=True,
    )
    gw.status = "ACTIVE"
    test_db.commit()

    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )
    test_db.add(GiveawayWinner(
        giveaway_id=gw.id,
        user_id=sample_catalog["user1"].id,
        ticket_id=winner_ticket.id,
        fulfillment_status="COMPLETED",
    ))
    test_db.commit()

    # Make telegram client fail on user 1002 (e.g. user blocked bot)
    def side_effect(chat_id, text, **kwargs):
        if chat_id == 1002:
            raise TelegramApiError("Forbidden: bot was blocked by the user")
        return {"ok": True}

    mock_client.send_message.side_effect = side_effect

    with patch("time.sleep"):
        bot._run_giveaway_winner_broadcast(gw.id, sample_catalog["user1"].id, winner_ticket.number)

    # All 3 users were attempted
    assert mock_client.send_message.call_count == 3

    # Audit log accurately tracks 2 sent, 1 failed
    audit = test_db.scalar(
        select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_WINNER_BROADCAST")
    )
    assert audit is not None
    assert audit.details["total"] == 3
    assert audit.details["sent"] == 2
    assert audit.details["failed"] == 1


def test_dispatch_called_on_winning_ticket_pick(test_engine, test_db, sample_catalog):
    bot, mock_client = _create_mock_bot(test_engine)
    gw_svc = GiveawayService(test_db)

    gw = gw_svc.create_giveaway(
        name="Interactive Trigger Draw",
        product_id=sample_catalog["product"].id,
        ticket_count=10,
        winner_count=1,
        auto_broadcast_winners=True,
    )
    gw.status = "ACTIVE"
    test_db.commit()

    winner_ticket = test_db.scalar(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
    )

    with patch.object(bot, "_dispatch_giveaway_winner_broadcast") as mock_dispatch, \
         patch.object(bot, "_send_or_edit"):
        bot._handle_giveaway_ticket_pick(
            chat_id=1001,
            db=test_db,
            user={"id": sample_catalog["user1"].telegram_user_id, "username": sample_catalog["user1"].username},
            giveaway_id=gw.id,
            ticket_number=winner_ticket.number,
            message_id=555,
        )
        mock_dispatch.assert_called_once_with(gw.id, sample_catalog["user1"].id, winner_ticket.number)


def test_admin_api_auto_broadcast_winners(test_db, sample_catalog):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.admin_dependencies import get_current_admin
    from app.models import AdminUser

    fake_admin = AdminUser(id=1, username="admin_tester", password_hash="fake", role="superadmin", is_active=True)

    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_current_admin] = lambda: fake_admin

    try:
        client = TestClient(app)

        # 1. Create with auto_broadcast_winners=False
        resp1 = client.post(
            "/api/v1/admin/giveaways",
            json={
                "name": "API Broadcast Off GW",
                "prize_type": "CUSTOM_MESSAGE",
                "winner_message": "Prize key: 123-ABC",
                "auto_broadcast_winners": False,
                "ticket_count": 10,
                "winner_count": 1,
            },
        )
        assert resp1.status_code == 201, resp1.text
        data1 = resp1.json()
        assert data1["auto_broadcast_winners"] is False

        # 2. Create with default auto_broadcast_winners (should be True)
        resp2 = client.post(
            "/api/v1/admin/giveaways",
            json={
                "name": "API Broadcast Default GW",
                "prize_type": "CUSTOM_MESSAGE",
                "winner_message": "Prize key: 456-DEF",
                "ticket_count": 10,
                "winner_count": 1,
            },
        )
        assert resp2.status_code == 201, resp2.text
        data2 = resp2.json()
        assert data2["auto_broadcast_winners"] is True

        # 3. Retrieve list and verify field
        resp_list = client.get("/api/v1/admin/giveaways")
        assert resp_list.status_code == 200
        items = resp_list.json()["items"]
        item_map = {item["id"]: item["auto_broadcast_winners"] for item in items}
        assert item_map[data1["id"]] is False
        assert item_map[data2["id"]] is True

        # 4. Retrieve detail and verify field
        resp_detail = client.get(f"/api/v1/admin/giveaways/{data1['id']}")
        assert resp_detail.status_code == 200
        assert resp_detail.json()["auto_broadcast_winners"] is False

    finally:
        app.dependency_overrides.clear()
