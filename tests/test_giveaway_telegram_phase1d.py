"""tests/test_giveaway_telegram_phase1d.py

Phase 1D Tests: Customer Giveaway Telegram UX
Tests:
  1. Giveaway button presence in Store menu
  2. Active giveaway list rendering & multiple active campaigns
  3. Empty giveaway list rendering
  4. Giveaway detail screen with ticket counts and clean probability
  5. Ticket selection keyboard generation & callback structure
  6. Callback query validation and execution against GiveawayService
  7. Result screens: WIN, LOSS, ALREADY_CLAIMED, COOLDOWN_ACTIVE, ALREADY_WON, EXPIRED_OR_ENDED
  8. Back navigation (Detail -> List -> Store)
  9. Callback answer guarantees (every callback is answered)
  10. Security: Zero winning numbers / is_winner metadata exposed in customer UI
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import Category, Giveaway, GiveawayTicket, Product, Provider, User
from app.services.giveaway_service import AttemptResult, AttemptResultType, GiveawayService
from app.telegram import TelegramBot


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": len(self.sent_messages) + len(self.edited_messages) + 1,
            "chat_id": telegram_user_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": message_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.edited_messages.append(msg)
        return msg

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> dict:
        ans = {"callback_query_id": callback_query_id, "text": text}
        self.answered_callbacks.append(ans)
        return ans


@pytest.fixture
def test_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def bot_setup(test_db):
    user = User(telegram_user_id=12345, username="customer_alice", first_name="Alice")
    category = Category(name="AI Tools", slug="ai-tools")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    test_db.add_all([user, category, provider])
    test_db.flush()

    product = Product(
        name="ChatGPT Plus 1 Month",
        provider_id=provider.id,
        supplier_product_id="gpt-1m",
        category_id=category.id,
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("700.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: test_db)
    return {
        "bot": bot,
        "client": client,
        "user": user,
        "product": product,
        "settings": settings,
        "db": test_db,
    }


# ===========================================================================
# 1. Store Entry Point
# ===========================================================================

def test_store_menu_contains_giveaways_button(bot_setup):
    """Verify customer store keyboard includes '🎉 Giveaways' linking to callback 'giveaways'."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]

    bot._show_store(12345, db)
    assert len(client.sent_messages) == 1
    markup = client.sent_messages[0]["reply_markup"]
    inline_keyboard = markup["inline_keyboard"]

    # Flatten all button tuples/dicts
    all_buttons = [btn for row in inline_keyboard for btn in row]
    giveaway_btn = next((b for b in all_buttons if b.get("callback_data") == "giveaways"), None)

    assert giveaway_btn is not None
    assert "Giveaways" in giveaway_btn["text"]


# ===========================================================================
# 2. Giveaway List Screen (Active & Empty)
# ===========================================================================

def test_giveaways_list_empty(bot_setup):
    """Verify empty giveaway list shows friendly message and back to store button."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]

    bot._show_giveaways(12345, db)
    msg = client.sent_messages[-1]
    callbacks = [
        btn["callback_data"]
        for row in msg["reply_markup"]["inline_keyboard"]
        for btn in row
    ]
    assert "store" in callbacks


def test_giveaways_list_multiple_active(bot_setup):
    """Verify multiple active giveaways render their name, winners, tickets, and probability."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw1 = gw_svc.create_giveaway(name="ChatGPT Plus Giveaway", product_id=product.id, ticket_count=20, winner_count=5)
    gw_svc.activate_giveaway(gw1.id)

    gw2 = gw_svc.create_giveaway(name="Gemini Pro Giveaway", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw2.id)

    bot._show_giveaways(12345, db)
    msg = client.sent_messages[-1]
    text = msg["text"]

    assert "Active Giveaways" in text
    assert "ChatGPT Plus Giveaway" in text
    assert "5 Winners" in text
    assert "20 Numbers" in text
    assert "25% Chance to Win" in text

    assert "Gemini Pro Giveaway" in text
    assert "1 Winner" in text
    assert "10 Numbers" in text
    assert "10% Chance to Win" in text

    # Verify buttons
    buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.get("callback_data") == f"giveaway:{gw1.id}" for b in buttons)
    assert any(b.get("callback_data") == f"giveaway:{gw2.id}" for b in buttons)
    assert any(b.get("callback_data") == "store" for b in buttons)


# ===========================================================================
# 3. Giveaway Detail & Ticket Keyboard
# ===========================================================================

def test_giveaway_detail_screen_and_ticket_keyboard(bot_setup):
    """Verify detail screen renders exact ticket count and safe probability without secret metadata."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="ChatGPT Plus Giveaway",
        product_id=product.id,
        ticket_count=20,
        winner_count=5,
        description="Win 1 month of ChatGPT Plus!",
    )
    gw_svc.activate_giveaway(gw.id)

    user_dict = {"id": 12345, "first_name": "Alice"}
    bot._show_giveaway_detail(12345, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    text = msg["text"]
    assert "ChatGPT Plus Giveaway" in text
    assert "Win 1 month of ChatGPT Plus!" in text
    assert "Winners: <b>5</b>" in text
    assert "Numbers: <b>20</b>" in text
    assert "Chance to Win: <b>25%</b>" in text
    assert "Choose your lucky number:" in text

    # Verify ticket buttons: exactly 20 numbered buttons + 1 Back button
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    ticket_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith(f"giveaway:pick:{gw.id}:")]
    assert len(ticket_buttons) == 20

    # Ensure no winning status is exposed in button text or callback data
    for idx, btn in enumerate(ticket_buttons, start=1):
        assert btn["text"] == f"{idx:02d}"
        assert btn["callback_data"] == f"giveaway:pick:{gw.id}:{idx}"
        assert "winner" not in btn["callback_data"]

    # Verify Back button
    assert any(b.get("callback_data") == "giveaways" for b in all_buttons)


# ===========================================================================
# 4. Result Screens (WIN, LOSS, ALREADY_CLAIMED, COOLDOWN, ALREADY_WON, ENDED)
# ===========================================================================

def test_giveaway_win_screen(bot_setup):
    """Verify WIN renders victory screen with winning number and My Orders link."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Win GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    user_dict = {"id": 12345, "first_name": "Alice"}

    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, winning_ticket.number)

    msg = client.sent_messages[-1]
    text = msg["text"]
    assert "CONGRATULATIONS!" in text
    assert "You won!" in text
    assert f"#{winning_ticket.number:02d}" in text
    assert "Prize secured!" in text

    buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.get("callback_data") == "orders" for b in buttons)
    assert any(b.get("callback_data") == "giveaways" for b in buttons)


def test_giveaway_loss_screen(bot_setup):
    """Verify LOSS renders hard luck screen with chosen number and cooldown info."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Loss GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    losing_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    user_dict = {"id": 12345, "first_name": "Alice"}

    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, losing_ticket.number)

    msg = client.sent_messages[-1]
    text = msg["text"]
    assert "Hard Luck!" in text
    assert f"#{losing_ticket.number:02d}" in text
    assert "Next attempt: in 1 hour" in text

    buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.get("callback_data") == "giveaways" for b in buttons)


def test_giveaway_already_claimed_screen(bot_setup):
    """Verify ALREADY_CLAIMED renders distinct 'too late' screen."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Race GW", product_id=product.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    # User 2 claims it first
    user2 = User(telegram_user_id=67890, username="bob")
    db.add(user2)
    db.commit()
    gw_svc.process_ticket_attempt(gw.id, user2.id, winning_ticket.number)

    # User 1 attempts the same claimed ticket
    user_dict = {"id": 12345, "first_name": "Alice"}
    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, winning_ticket.number)

    msg = client.sent_messages[-1]
    text = msg["text"]
    assert "Too late!" in text
    assert f"Winning number <b>#{winning_ticket.number:02d}</b> was just claimed" in text
    assert "You lost." not in text


def test_giveaway_cooldown_active_screen(bot_setup):
    """Verify second attempt within 1 hour displays remaining cooldown."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Cooldown GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    losing_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    user_dict = {"id": 12345, "first_name": "Alice"}

    # Attempt 1: Loss
    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, losing_ticket.number)

    # Attempt 2: Cooldown
    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, losing_ticket.number)

    msg = client.sent_messages[-1]
    text = msg["text"]
    assert "You're on cooldown." in text
    assert "minute" in text


def test_giveaway_already_won_blocked(bot_setup):
    """Verify winner cannot participate again and is redirected to My Orders."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Already Won GW", product_id=product.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    user_dict = {"id": 12345, "first_name": "Alice"}

    # Win first
    bot._handle_giveaway_ticket_pick(12345, db, user_dict, gw.id, winning_ticket.number)

    # Viewing detail screen now shows Already Won
    bot._show_giveaway_detail(12345, db, user_dict, gw.id)
    msg = client.sent_messages[-1]
    assert "You already won this Giveaway!" in msg["text"]
    buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.get("callback_data") == "orders" for b in buttons)


def test_giveaway_ended_screen(bot_setup):
    """Verify ended giveaway blocks participation and shows ended notice."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Ended GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    gw_svc.end_giveaway(gw.id)

    user_dict = {"id": 12345, "first_name": "Alice"}
    bot._show_giveaway_detail(12345, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    assert "This Giveaway has ended" in msg["text"]


# ===========================================================================
# 5. Callback Routing & Answering Guarantees
# ===========================================================================

def test_callback_query_routing_and_answering(bot_setup):
    """Verify incoming Telegram callback updates are routed and answered properly."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Callback GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    # 1. 'giveaways' callback
    update_list = {
        "callback_query": {
            "id": "cb_001",
            "data": "giveaways",
            "message": {"message_id": 101, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    }
    bot.handle_update(update_list)
    assert any(a["callback_query_id"] == "cb_001" for a in client.answered_callbacks)

    # 2. 'giveaway:<id>' callback
    update_detail = {
        "callback_query": {
            "id": "cb_002",
            "data": f"giveaway:{gw.id}",
            "message": {"message_id": 102, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    }
    bot.handle_update(update_detail)
    assert any(a["callback_query_id"] == "cb_002" for a in client.answered_callbacks)

    # 3. 'giveaway:pick:<id>:<num>' callback
    update_pick = {
        "callback_query": {
            "id": "cb_003",
            "data": f"giveaway:pick:{gw.id}:1",
            "message": {"message_id": 103, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    }
    bot.handle_update(update_pick)
    assert any(a["callback_query_id"] == "cb_003" for a in client.answered_callbacks)


def test_invalid_and_missing_giveaway_callbacks_handled_safely(bot_setup):
    """Verify malformed callback data and missing giveaway IDs never crash or leak details."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]

    # 1. Non-numeric giveaway ID
    bot.handle_update({
        "callback_query": {
            "id": "cb_bad_1",
            "data": "giveaway:invalid_id",
            "message": {"message_id": 201, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    })
    # Falls back safely to list view
    assert any(a["callback_query_id"] == "cb_bad_1" for a in client.answered_callbacks)

    # 2. Malformed pick callback
    bot.handle_update({
        "callback_query": {
            "id": "cb_bad_2",
            "data": "giveaway:pick:abc:xyz",
            "message": {"message_id": 202, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    })
    assert any(a["callback_query_id"] == "cb_bad_2" for a in client.answered_callbacks)

    # 3. Non-existent giveaway ID
    bot.handle_update({
        "callback_query": {
            "id": "cb_missing",
            "data": "giveaway:99999",
            "message": {"message_id": 203, "chat": {"id": 12345}},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    })
    assert any(a["callback_query_id"] == "cb_missing" for a in client.answered_callbacks)
    # Renders ended/unavailable gracefully
    assert "This Giveaway has ended" in client.edited_messages[-1]["text"] or "unavailable" in client.edited_messages[-1]["text"]


def test_giveaway_probability_formatting(bot_setup):
    """Verify chance to win is formatted cleanly (e.g. 12.5% and 20%)."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]
    db = bot_setup["db"]
    product = bot_setup["product"]
    settings = bot_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    # 1/8 = 12.5%
    gw = gw_svc.create_giveaway(name="Prob GW", product_id=product.id, ticket_count=8, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    user_dict = {"id": 12345, "first_name": "Alice"}
    bot._show_giveaway_detail(12345, db, user_dict, gw.id)
    msg = client.sent_messages[-1]
    assert "12.5% Chance to Win" in msg["text"] or "Chance to Win: <b>12.5%</b>" in msg["text"]


def test_command_giveaways_routing(bot_setup):
    """Verify /giveaways text command routes to _show_giveaways."""
    bot = bot_setup["bot"]
    client = bot_setup["client"]

    update = {
        "message": {
            "text": "/giveaways",
            "chat": {"id": 12345},
            "from": {"id": 12345, "first_name": "Alice"},
        }
    }
    bot.handle_update(update)
    assert len(client.sent_messages) == 1
    assert "giveaways" in client.sent_messages[0]["text"].lower()
