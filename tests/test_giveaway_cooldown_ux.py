"""tests/test_giveaway_cooldown_ux.py

Tests for Giveaway Cooldown UX Pre-Check and Stale Callback Protection:
1. Fresh user opens Giveaway -> ticket keyboard is shown.
2. User with active cooldown opens Giveaway -> ticket keyboard is NOT shown.
3. User with active cooldown -> cooldown message is shown.
4. Cooldown remaining time is displayed correctly.
5. User after cooldown expiration -> ticket keyboard is shown again.
6. User who already won -> ticket keyboard is NOT shown.
7. Stale ticket callback during cooldown -> backend still rejects with COOLDOWN_ACTIVE.
8. Customer never receives winning-number information on cooldown screen.
9. Existing LOSS flow still applies the cooldown.
10. Existing WIN flow remains unchanged.
11. Unit tests for GiveawayService.get_remaining_cooldown().
"""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import Category, Giveaway, GiveawayParticipant, GiveawayTicket, Product, Provider, User
from app.services.giveaway_service import (
    COOLDOWN_SECONDS,
    AttemptResultType,
    GiveawayService,
    utc_now,
)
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
def setup_env(test_db):
    user = User(telegram_user_id=12345, username="customer_alice", first_name="Alice")
    category = Category(name="Streaming", slug="streaming")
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
# 1. Fresh user opens Giveaway -> ticket keyboard is shown
# ===========================================================================

def test_fresh_user_opens_giveaway_shows_ticket_keyboard(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Fresh GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=2,
    )
    gw_svc.activate_giveaway(gw.id)

    user_dict = {"id": 12345, "first_name": "Alice"}
    bot._show_giveaway_detail(12345, db, user_dict, gw.id)

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[-1]
    assert "Choose your lucky number:" in msg["text"]

    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    ticket_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith(f"giveaway:pick:{gw.id}:")]
    assert len(ticket_buttons) == 10


# ===========================================================================
# 2. User with active cooldown opens Giveaway -> NO ticket keyboard, cooldown message shown
# ===========================================================================

def test_user_on_active_cooldown_opens_giveaway_shows_cooldown_screen(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Active Cooldown GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # User participates and loses (starts 1-hour cooldown)
    losing_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    res = gw_svc.process_ticket_attempt(gw.id, user.id, losing_ticket.number)
    assert res.type == AttemptResultType.LOSS

    # User re-opens the giveaway detail screen
    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    text = msg["text"]

    # Must show cooldown message
    assert "You're on cooldown." in text
    assert "You can try again in:" in text
    assert "minute" in text

    # Must NOT show ticket selection text
    assert "Choose your lucky number:" not in text

    # Must NOT show any ticket buttons
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    ticket_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith("giveaway:pick:")]
    assert len(ticket_buttons) == 0

    # Must have Back button
    assert any(b.get("callback_data") == "giveaways" for b in all_buttons)


# ===========================================================================
# 3. Cooldown remaining time is displayed correctly (e.g. 58 minutes, 1 minute)
# ===========================================================================

def test_cooldown_remaining_time_displayed_accurately(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Time Check GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # Set participant last_attempted_at to 120 seconds ago (58 minutes remaining)
    now = utc_now()
    two_mins_ago = now - timedelta(seconds=120)
    participant = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        is_winner=False,
        last_attempted_at=two_mins_ago,
    )
    db.add(participant)
    db.commit()

    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    assert "58 minutes" in msg["text"]

    # Test 59 minutes and 50 seconds elapsed (10 seconds remaining -> 1 minute)
    almost_expired = now - timedelta(seconds=3590)
    participant.last_attempted_at = almost_expired
    db.commit()

    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)
    msg2 = client.sent_messages[-1]
    assert "1 minute" in msg2["text"]
    assert "1 minutes" not in msg2["text"]


# ===========================================================================
# 4. User after cooldown expiration -> ticket keyboard is shown again
# ===========================================================================

def test_user_after_cooldown_expiration_shows_ticket_keyboard(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Expired Cooldown GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # Participant whose cooldown expired (e.g. 61 minutes ago)
    now = utc_now()
    past_time = now - timedelta(minutes=61)
    participant = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        is_winner=False,
        last_attempted_at=past_time,
    )
    db.add(participant)
    db.commit()

    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    assert "Choose your lucky number:" in msg["text"]
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    ticket_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith(f"giveaway:pick:{gw.id}:")]
    assert len(ticket_buttons) == 10


# ===========================================================================
# 5. User who already won -> ticket keyboard is NOT shown
# ===========================================================================

def test_user_who_already_won_shows_already_won_screen_not_keyboard(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Winner GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=2,
    )
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    assert res.type == AttemptResultType.WIN

    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)

    msg = client.sent_messages[-1]
    assert "You already won this Giveaway!" in msg["text"]
    assert "Choose your lucky number:" not in msg["text"]

    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    ticket_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith("giveaway:pick:")]
    assert len(ticket_buttons) == 0


# ===========================================================================
# 6. Stale ticket callback during cooldown -> rejected with COOLDOWN_ACTIVE and renders cooldown
# ===========================================================================

def test_stale_ticket_callback_during_cooldown_rejected_and_shows_cooldown_screen(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Stale Callback GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # First attempt (loss)
    losing_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._handle_giveaway_ticket_pick(user.telegram_user_id, db, user_dict, gw.id, losing_ticket.number)

    # Simulate stale callback query clicking another ticket immediately
    another_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.number != losing_ticket.number)
    bot.handle_update({
        "callback_query": {
            "id": "cb_stale_cooldown",
            "data": f"giveaway:pick:{gw.id}:{another_ticket.number}",
            "message": {"message_id": 200, "chat": {"id": user.telegram_user_id}},
            "from": {
                "id": user.telegram_user_id,
                "first_name": user.first_name,
                "username": user.username,
            },
        }
    })

    # Message must be updated with cooldown screen, not ticket keyboard
    all_msgs = client.sent_messages + client.edited_messages
    last_msg = all_msgs[-1]
    assert "You're on cooldown." in last_msg["text"]
    assert "Choose your lucky number:" not in last_msg["text"]


# ===========================================================================
# 7. Customer privacy: No winning-ticket info on cooldown screen
# ===========================================================================

def test_cooldown_screen_never_exposes_winning_information(setup_env):
    bot = setup_env["bot"]
    client = setup_env["client"]
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Privacy GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # Put user on cooldown
    now = utc_now()
    participant = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        is_winner=False,
        last_attempted_at=now - timedelta(minutes=10),
    )
    db.add(participant)
    db.commit()

    user_dict = {"id": user.telegram_user_id, "first_name": user.first_name}
    bot._show_giveaway_detail(user.telegram_user_id, db, user_dict, gw.id)

    text = client.sent_messages[-1]["text"]
    assert "is_winner" not in text
    assert "Winning" not in text
    assert "🏆" not in text  # no winner badge in cooldown text


# ===========================================================================
# 8. Unit tests for GiveawayService.get_remaining_cooldown()
# ===========================================================================

def test_service_get_remaining_cooldown_calculations(setup_env):
    db = setup_env["db"]
    user = setup_env["user"]
    product = setup_env["product"]
    settings = setup_env["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Calc GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    # 1. Non-existent participant -> 0
    assert gw_svc.get_remaining_cooldown(gw.id, user.id) == 0

    # 2. Participant who already won -> 0
    ref_now = utc_now()
    p = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        is_winner=True,
        last_attempted_at=ref_now - timedelta(seconds=100),
    )
    db.add(p)
    db.commit()
    assert gw_svc.get_remaining_cooldown(gw.id, user.id) == 0

    # 3. Participant on active cooldown (1000s elapsed -> 2600s remaining)
    p.is_winner = False
    p.last_attempted_at = ref_now - timedelta(seconds=1000)
    db.commit()
    rem = gw_svc.get_remaining_cooldown(gw.id, user.id, now=ref_now)
    assert rem == 2600

    # 4. Exactly expired (3600s elapsed -> 0)
    p.last_attempted_at = ref_now - timedelta(seconds=COOLDOWN_SECONDS)
    db.commit()
    assert gw_svc.get_remaining_cooldown(gw.id, user.id, now=ref_now) == 0

    # 5. Past expiry (4000s elapsed -> 0)
    p.last_attempted_at = ref_now - timedelta(seconds=4000)
    db.commit()
    assert gw_svc.get_remaining_cooldown(gw.id, user.id, now=ref_now) == 0

    # 6. Timezone-naive datetime compatibility
    naive_dt = datetime.now()  # naive
    p.last_attempted_at = naive_dt
    db.commit()
    rem_naive = gw_svc.get_remaining_cooldown(gw.id, user.id)
    assert rem_naive > 0  # should calculate without throwing TypeError
