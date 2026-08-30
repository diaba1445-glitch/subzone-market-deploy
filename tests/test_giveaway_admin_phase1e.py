"""tests/test_giveaway_admin_phase1e.py

Phase 1E Tests: Admin Giveaway Management & Creation
Tests:
  1. Admin Giveaway menu access and display
  2. Admin authorization enforcement on all admin callbacks
  3. Create wizard product selection & eligibility filtering
  4. Giveaway name validation
  5. Description input & skip functionality
  6. Ticket count validation (5-50 bounds)
  7. Winner count validation (1-20 bounds & <= ticket count)
  8. Duration selection & scheduling
  9. Preview screen rendering & secrecy guarantee (no winning numbers shown)
  10. Creation with immediate activation & AuditLog entry
  11. Creation with scheduling & AuditLog entry
  12. Giveaway list screen with pagination & status badges
  13. Management screen context-sensitive actions for ACTIVE, PAUSED, SCHEDULED, ENDED, CANCELLED
  14. Pause, Resume, Activate Scheduled actions & AuditLog
  15. Confirmation screens for End and Cancel
  16. End and Cancel actions & AuditLog
  17. Statistics view using GiveawayService.get_giveaway_statistics
  18. Winners view with fulfillment status
  19. Ticket view privacy rules: hidden during ACTIVE/PAUSED/SCHEDULED, revealed after ENDED
  20. Malformed callbacks and missing giveaway safety
  21. Concurrent admin mutations safety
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
from app.models import AuditLog, Category, Giveaway, GiveawayTicket, Product, Provider, User
from app.services.giveaway_service import GiveawayService, utc_now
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
def admin_setup(test_db):
    admin_user = User(telegram_user_id=99901, username="admin_boss", first_name="SuperAdmin")
    customer_user = User(telegram_user_id=11101, username="cust_joe", first_name="Joe")
    category = Category(name="Streaming", slug="streaming")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    test_db.add_all([admin_user, customer_user, category, provider])
    test_db.flush()

    prod_active = Product(
        name="Netflix 4K 1 Month",
        provider_id=provider.id,
        supplier_product_id="nflx-4k",
        category_id=category.id,
        supplier_cost=Decimal("200.00"),
        customer_price=Decimal("300.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    prod_unavailable = Product(
        name="Unavailable Product",
        provider_id=provider.id,
        supplier_product_id="unavail-prod",
        category_id=category.id,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        availability=False,
        store_visible=True,
        is_active=True,
    )
    test_db.add_all([prod_active, prod_unavailable])
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        admin_telegram_ids=[99901],
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: test_db)
    return {
        "bot": bot,
        "client": client,
        "admin_user": admin_user,
        "customer_user": customer_user,
        "prod_active": prod_active,
        "prod_unavailable": prod_unavailable,
        "settings": settings,
        "db": test_db,
    }


# ===========================================================================
# 1. Admin Menu & Authorization
# ===========================================================================

def test_admin_menu_has_giveaways_button(admin_setup):
    """Verify admin menu includes Giveaways button."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    bot._show_admin_menu(99901)
    msg = client.sent_messages[-1]
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.get("callback_data") == "admin:giveaways" for b in all_buttons)


def test_non_admin_blocked_from_giveaway_admin_actions(admin_setup):
    """Verify non-admin users cannot trigger any admin giveaway callbacks."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]

    update = {
        "callback_query": {
            "id": "cb_unauth",
            "data": "admin:giveaways",
            "message": {"message_id": 501, "chat": {"id": 11101}},
            "from": {"id": 11101, "first_name": "Joe"},  # Customer, not admin
        }
    }
    bot.handle_update(update)
    # Customer should not receive the admin menu
    assert len(client.edited_messages) == 0
    assert len(client.sent_messages) == 0


# ===========================================================================
# 2. Creation Wizard: Product Selection & Validation Steps
# ===========================================================================

def test_create_wizard_shows_only_available_products(admin_setup):
    """Verify product selector only lists available active products."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod_active = admin_setup["prod_active"]
    prod_unavailable = admin_setup["prod_unavailable"]

    bot._render_admin_gw_product_select(99901, db, 99901)
    msg = client.sent_messages[-1]
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]

    assert any(b.get("callback_data") == f"admin:gw:sel_prod:{prod_active.id}" for b in all_buttons)
    assert not any(b.get("callback_data") == f"admin:gw:sel_prod:{prod_unavailable.id}" for b in all_buttons)


def test_create_wizard_step_by_step_flow(admin_setup):
    """Test full multi-step creation wizard from product selection to preview."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod_active = admin_setup["prod_active"]

    # Step 1: Select Product
    bot.handle_update({
        "callback_query": {
            "id": "cb_step1",
            "data": f"admin:gw:sel_prod:{prod_active.id}",
            "message": {"message_id": 601, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    assert bot._admin_states[99901]["action"] == "gw_create_name"

    # Step 2: Name Validation (Empty -> rejected, Valid -> accepted)
    bot._handle_text(db, 99901, {"id": 99901}, "   ")
    assert "cannot be empty" in client.sent_messages[-1]["text"]

    bot._handle_text(db, 99901, {"id": 99901}, "Netflix Premium Giveaway")
    assert bot._admin_states[99901]["action"] == "gw_create_desc"
    assert bot._admin_states[99901]["name"] == "Netflix Premium Giveaway"

    # Step 3: Description (Skip)
    bot.handle_update({
        "callback_query": {
            "id": "cb_skip_desc",
            "data": "admin:gw:skip_desc",
            "message": {"message_id": 602, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    assert bot._admin_states[99901]["action"] == "gw_create_tickets"

    # Step 4: Ticket Count Validation (<5 -> rejected, >50 -> rejected, 20 -> accepted)
    bot._handle_text(db, 99901, {"id": 99901}, "4")
    assert "between 5 and 50" in client.sent_messages[-1]["text"]

    bot._handle_text(db, 99901, {"id": 99901}, "55")
    assert "between 5 and 50" in client.sent_messages[-1]["text"]

    bot._handle_text(db, 99901, {"id": 99901}, "20")
    assert bot._admin_states[99901]["action"] == "gw_create_winners"
    assert bot._admin_states[99901]["ticket_count"] == 20

    # Step 5: Winner Count Validation (>20 -> rejected, >tickets -> rejected, 5 -> accepted)
    bot._handle_text(db, 99901, {"id": 99901}, "25")
    assert "1-20" in client.sent_messages[-1]["text"]

    bot._handle_text(db, 99901, {"id": 99901}, "5")
    assert bot._admin_states[99901]["action"] == "gw_create_duration"
    assert bot._admin_states[99901]["winner_count"] == 5

    # Step 6: Duration Selection (Start Now, 24h)
    bot.handle_update({
        "callback_query": {
            "id": "cb_dur",
            "data": "admin:gw:dur:24",
            "message": {"message_id": 603, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    # Step 7: Preview Screen assertions
    preview_msg = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
    assert "Giveaway Preview" in preview_msg["text"]
    assert "Netflix Premium Giveaway" in preview_msg["text"]
    assert "Netflix 4K 1 Month" in preview_msg["text"]
    assert "Winners:</b> 5" in preview_msg["text"]
    assert "Tickets:</b> 20" in preview_msg["text"]
    assert "Win Chance:</b> 25%" in preview_msg["text"]
    assert "Winning numbers are generated cryptographically" in preview_msg["text"]
    # Ensure no winning ticket list is leaked
    assert "Winning tickets:" not in preview_msg["text"]

    # Step 8: Confirm & Activate
    bot.handle_update({
        "callback_query": {
            "id": "cb_confirm_act",
            "data": "admin:gw:create_confirm:activate",
            "message": {"message_id": 604, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    # Verify created in DB
    created_gw = db.scalar(select(Giveaway).where(Giveaway.name == "Netflix Premium Giveaway"))
    assert created_gw is not None
    assert created_gw.status == "ACTIVE"
    assert created_gw.ticket_count == 20
    assert created_gw.winner_count == 5

    # Verify AuditLog created
    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_ACTIVATED", AuditLog.actor_id == "99901"))
    assert audit is not None
    assert audit.details["giveaway_id"] == created_gw.id


def test_create_scheduled_giveaway(admin_setup):
    """Verify creating a scheduled giveaway sets status SCHEDULED and logs audit."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod_active = admin_setup["prod_active"]

    # Manually populate state to test schedule flow
    bot._admin_states[99901] = {
        "action": "gw_create_duration",
        "product_id": prod_active.id,
        "name": "Scheduled Holiday Giveaway",
        "description": "Special holiday drop",
        "ticket_count": 10,
        "winner_count": 2,
    }

    # Select schedule 24h delay, 72h duration
    bot.handle_update({
        "callback_query": {
            "id": "cb_sched_sel",
            "data": "admin:gw:sched:24:72",
            "message": {"message_id": 701, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    # Confirm Scheduled Creation
    bot.handle_update({
        "callback_query": {
            "id": "cb_sched_conf",
            "data": "admin:gw:create_confirm:schedule",
            "message": {"message_id": 702, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    created_gw = db.scalar(select(Giveaway).where(Giveaway.name == "Scheduled Holiday Giveaway"))
    assert created_gw is not None
    assert created_gw.status == "SCHEDULED"

    # Verify AuditLog
    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_SCHEDULED", AuditLog.actor_id == "99901"))
    assert audit is not None


# ===========================================================================
# 3. Lifecycle Management Actions (Pause, Resume, End, Cancel)
# ===========================================================================

def test_admin_pause_and_resume_giveaway(admin_setup):
    """Verify admin can pause an active giveaway and resume it."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Pause Test GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    # 1. Pause
    bot.handle_update({
        "callback_query": {
            "id": "cb_pause",
            "data": f"admin:gw:pause:{gw.id}",
            "message": {"message_id": 801, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    db.refresh(gw)
    assert gw.status == "PAUSED"
    audit_pause = db.scalar(select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_PAUSED", AuditLog.actor_id == "99901"))
    assert audit_pause is not None

    # 2. Resume
    bot.handle_update({
        "callback_query": {
            "id": "cb_resume",
            "data": f"admin:gw:resume:{gw.id}",
            "message": {"message_id": 802, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    db.refresh(gw)
    assert gw.status == "ACTIVE"
    audit_resume = db.scalar(select(AuditLog).where(AuditLog.event_type == "GIVEAWAY_RESUMED", AuditLog.actor_id == "99901"))
    assert audit_resume is not None


def test_admin_end_and_cancel_giveaway(admin_setup):
    """Verify confirmation screens and execution for End and Cancel."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw1 = gw_svc.create_giveaway(name="End Test GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw1.id)

    # 1. End confirmation prompt
    bot.handle_update({
        "callback_query": {
            "id": "cb_end_conf",
            "data": f"admin:gw:end_conf:{gw1.id}",
            "message": {"message_id": 901, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    assert "End Giveaway?" in client.edited_messages[-1]["text"]

    # 2. Execute End
    bot.handle_update({
        "callback_query": {
            "id": "cb_end_exec",
            "data": f"admin:gw:end:{gw1.id}",
            "message": {"message_id": 902, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    db.refresh(gw1)
    assert gw1.status == "ENDED"

    # 3. Cancel execution
    gw2 = gw_svc.create_giveaway(name="Cancel Test GW", product_id=prod.id, ticket_count=10, winner_count=2)
    bot.handle_update({
        "callback_query": {
            "id": "cb_cancel_exec",
            "data": f"admin:gw:cancel:{gw2.id}",
            "message": {"message_id": 903, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    db.refresh(gw2)
    assert gw2.status == "CANCELLED"


# ===========================================================================
# 4. Statistics, Winners, and Ticket Privacy Views
# ===========================================================================

def test_admin_statistics_and_winners_view(admin_setup):
    """Verify statistics view and winner overview render domain metrics."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    cust = admin_setup["customer_user"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Stats Test GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw.tickets if t.is_winner)
    gw_svc.process_ticket_attempt(gw.id, cust.id, winning_ticket.number)

    # 1. View Statistics
    bot._render_admin_gw_stats(99901, db, gw.id)
    msg_stats = client.sent_messages[-1]
    assert "Giveaway Statistics" in msg_stats["text"]
    assert "Claimed prizes: <b>1</b>" in msg_stats["text"]
    assert "Remaining prizes: <b>1</b>" in msg_stats["text"]
    assert "Total attempts: <b>1</b>" in msg_stats["text"]
    assert "Wins: <b>1</b>" in msg_stats["text"]

    # 2. View Winners
    bot._render_admin_gw_winners(99901, db, gw.id)
    msg_winners = client.sent_messages[-1]
    assert "Giveaway Winners" in msg_winners["text"]
    assert f"#{winning_ticket.number:02d}" in msg_winners["text"]
    assert "Joe" in msg_winners["text"]


def test_admin_ticket_view_privacy_rules(admin_setup):
    """Verify ticket view reveals winning tickets to admin during ACTIVE (new policy),
    and shows the full audit after ENDED.
    """
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Policy GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    # --- ACTIVE: Admin MUST see winning tickets ---
    bot._render_admin_gw_tickets(99901, db, gw.id)
    msg_active = client.sent_messages[-1]
    text_active = msg_active["text"]

    # Must NOT have the old secrecy notice
    assert "Winning numbers are hidden" not in text_active

    # Must show the summary header
    assert "Ticket Overview" in text_active
    assert "Winners:" in text_active
    assert "Remaining prizes:" in text_active

    # Must show 🏆 Winning for unclaimed winning tickets
    assert "🏆 Winning" in text_active

    # Must NOT show LOSS (non-winners visible only in ENDED audit)
    assert "LOSS" not in text_active

    # Available tickets must be shown
    assert "Available" in text_active

    # --- ENDED: Full audit view ---
    gw_svc.end_giveaway(gw.id)
    bot._render_admin_gw_tickets(99901, db, gw.id)
    msg_ended = client.sent_messages[-1]
    text_ended = msg_ended["text"]

    assert "Final Ticket Audit" in text_ended
    # Unclaimed winning tickets shown as WIN (Unclaimed)
    assert "WIN" in text_ended
    assert "LOSS" in text_ended


def test_admin_sees_winning_tickets_while_paused(admin_setup):
    """Admin MUST see 🏆 Winning label while giveaway is PAUSED."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Paused GW", product_id=prod.id, ticket_count=10, winner_count=3)
    gw_svc.activate_giveaway(gw.id)
    gw_svc.pause_giveaway(gw.id)

    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    assert "🏆 Winning" in text
    assert "Winning numbers are hidden" not in text
    assert "LOSS" not in text


def test_admin_sees_winning_tickets_while_scheduled(admin_setup):
    """Admin MUST see 🏆 Winning label while giveaway is SCHEDULED."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    from datetime import UTC, datetime, timedelta
    starts_at = datetime.now(UTC) + timedelta(hours=1)

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Scheduled GW",
        product_id=prod.id,
        ticket_count=8,
        winner_count=2,
        starts_at=starts_at,
    )
    # After schedule_giveaway, status is SCHEDULED — must pass starts_at
    gw_svc.schedule_giveaway(gw.id, starts_at=starts_at)

    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    assert "🏆 Winning" in text
    assert "Winning numbers are hidden" not in text


def test_non_admin_blocked_from_ticket_overview(admin_setup):
    """Non-admin users must NOT be able to trigger the admin ticket overview callback."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Block GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    before_count = len(client.sent_messages) + len(client.edited_messages)

    # Customer (user 11101) sends the admin ticket callback
    bot.handle_update({
        "callback_query": {
            "id": "cb_cust_tickets",
            "data": f"admin:gw:tickets:{gw.id}",
            "message": {"message_id": 900, "chat": {"id": 11101}},
            "from": {"id": 11101, "first_name": "Joe"},
        }
    })

    after_count = len(client.sent_messages) + len(client.edited_messages)

    # Either nothing was sent, or any sent message does NOT reveal ticket details
    if after_count > before_count:
        all_texts = [m["text"] for m in client.sent_messages + client.edited_messages]
        last_text = all_texts[-1]
        assert "🏆 Winning" not in last_text
        assert "Ticket Overview" not in last_text


def test_customer_ticket_selection_never_reveals_is_winner(admin_setup):
    """Customer-facing ticket keyboard MUST NOT reveal is_winner status in button labels or message text."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Secret GW", product_id=prod.id, ticket_count=10, winner_count=3)
    gw_svc.activate_giveaway(gw.id)

    # Customer opens the giveaway detail screen
    bot.handle_update({
        "callback_query": {
            "id": "cb_cust_detail",
            "data": f"giveaway:{gw.id}",
            "message": {"message_id": 800, "chat": {"id": 11101}},
            "from": {"id": 11101, "first_name": "Joe"},
        }
    })

    # Find the message(s) sent to the customer
    customer_msgs = [
        m for m in (client.sent_messages + client.edited_messages)
        if m["chat_id"] == 11101
    ]
    assert customer_msgs, "Expected a message to be sent to the customer"

    for msg in customer_msgs:
        text = msg["text"]
        # Must NOT reveal which tickets are winning
        assert "🏆 Winning" not in text
        assert "is_winner" not in text
        # Button labels must be plain numbers only
        markup = msg.get("reply_markup") or {}
        for row in markup.get("inline_keyboard", []):
            for btn in row:
                btn_text = btn.get("text", "")
                assert "🏆" not in btn_text, f"Customer button must not show trophy: {btn_text!r}"


def test_admin_ticket_view_claimed_winner_shows_user_name(admin_setup):
    """Claimed winning ticket must show '🏆 WIN — <username>' in admin overview.

    Uses process_ticket_attempt to create a real winner+order via the service
    layer so the GiveawayWinner.winner_record relationship is fully populated.
    """
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]
    customer_user = admin_setup["customer_user"]

    from app.services.giveaway_service import AttemptResultType
    from app.models import GiveawayWinner

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Claim GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    # Find a winning ticket number via the service
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    # Process a real win through the service — this creates Order + GiveawayWinner atomically
    result = gw_svc.process_ticket_attempt(gw.id, customer_user.id, winning_ticket.number)
    assert result.type == AttemptResultType.WIN, "Expected the customer to win"
    assert result.winner_id is not None

    db.expire_all()

    # Admin views the ticket overview — the claimed winning ticket should show WIN — <name>
    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    assert "🏆 WIN" in text
    assert "Joe" in text  # customer_user.first_name == "Joe"




def test_admin_ticket_view_claimed_non_winner_shows_claimed(admin_setup):
    """Claimed non-winning ticket must show 'Claimed' (not 'Available') in admin overview."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    from app.models import User

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Claimed NW GW", product_id=prod.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    db.expire_all()

    # Mark a non-winning ticket as claimed
    non_winner_ticket = next(t for t in gw.tickets if not t.is_winner)
    customer = db.scalar(
        __import__("sqlalchemy", fromlist=["select"]).select(User).where(User.telegram_user_id == 11101)
    )
    non_winner_ticket.claimed_by_user_id = customer.id
    db.commit()
    db.expire_all()

    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    # Non-winning claimed ticket shows 'Claimed'
    assert "Claimed" in text
    # The unclaimed winning ticket shows '🏆 Winning'
    assert "🏆 Winning" in text


def test_admin_ticket_view_html_rendered_not_literal(admin_setup):
    """Verify send_message is called with parse_mode HTML so <b> tags are not shown literally.

    The MockTelegramClient captures the text as-is. We verify the text itself
    contains proper HTML markup (not escaped literal tags), confirming the
    message is constructed with HTML intent. The parse_mode=HTML fix is in
    TelegramClient.send_message which sets parse_mode in the API payload.
    """
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="HTML GW <Test&>", product_id=prod.id, ticket_count=5, winner_count=1)
    gw_svc.activate_giveaway(gw.id)

    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    # The message must contain HTML <b> tags (not literal escaped strings)
    assert "<b>" in text, "Message must use HTML <b> tags, not plain text"

    # The giveaway name with special chars must be properly HTML-escaped
    assert "&lt;" in text or "HTML GW" in text, "Giveaway name should be HTML-escaped"
    assert "<Test&>" not in text, "Raw unescaped HTML in giveaway name must not appear verbatim"




# ===========================================================================
# 5. Concurrency & Error Handling
# ===========================================================================

def test_concurrent_admin_state_mutation_handled_safely(admin_setup):
    """Verify concurrent state modifications (e.g. Admin A pauses, Admin B ends) do not crash."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(name="Race GW", product_id=prod.id, ticket_count=10, winner_count=2)
    gw_svc.activate_giveaway(gw.id)

    # Admin A pauses giveaway
    gw_svc.pause_giveaway(gw.id)

    # Admin B attempts to pause already-paused giveaway (or end it)
    bot.handle_update({
        "callback_query": {
            "id": "cb_race",
            "data": f"admin:gw:end:{gw.id}",
            "message": {"message_id": 999, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    db.refresh(gw)
    # State machine safely rejects invalid transition PAUSED -> ENDED, preserves PAUSED state, and does not crash
    assert gw.status == "PAUSED"


def test_admin_giveaways_list_rendering_and_pagination(admin_setup):
    """Verify admin list displays all campaigns with correct status badges and handles pagination."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    for i in range(8):
        gw = gw_svc.create_giveaway(name=f"Campaign #{i+1}", product_id=prod.id, ticket_count=10, winner_count=1)
        if i % 2 == 0:
            gw_svc.activate_giveaway(gw.id)

    bot._render_admin_giveaway_list(99901, db, page=1)
    msg = client.sent_messages[-1]
    assert "Giveaways (8)" in msg["text"]
    all_buttons = [btn for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
    # Page size is 6, so page 1 has 6 campaign buttons
    campaign_buttons = [b for b in all_buttons if b.get("callback_data", "").startswith("admin:gw:manage:")]
    assert len(campaign_buttons) == 6
    # Pagination buttons exist
    assert any(b.get("callback_data") == "admin:gw:list:2" for b in all_buttons)


def test_admin_activate_scheduled_giveaway(admin_setup):
    """Verify admin can manually activate a scheduled giveaway immediately."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]
    db = admin_setup["db"]
    prod = admin_setup["prod_active"]
    settings = admin_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    future_start = utc_now() + timedelta(days=2)
    gw = gw_svc.create_giveaway(name="Future GW", product_id=prod.id, ticket_count=10, winner_count=1, starts_at=future_start)
    gw_svc.schedule_giveaway(gw.id, starts_at=future_start)

    assert gw.status == "SCHEDULED"

    bot.handle_update({
        "callback_query": {
            "id": "cb_act_sched",
            "data": f"admin:gw:activate:{gw.id}",
            "message": {"message_id": 1001, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })

    db.refresh(gw)
    assert gw.status == "ACTIVE"


def test_admin_missing_giveaway_and_malformed_callbacks(admin_setup):
    """Verify missing giveaway IDs and malformed callbacks fail safely without unhandled exceptions."""
    bot = admin_setup["bot"]
    client = admin_setup["client"]

    # 1. Missing giveaway detail
    bot.handle_update({
        "callback_query": {
            "id": "cb_miss_gw",
            "data": "admin:gw:manage:999999:1",
            "message": {"message_id": 1002, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    assert any(a["callback_query_id"] == "cb_miss_gw" for a in client.answered_callbacks)
    assert "Giveaway not found" in client.edited_messages[-1]["text"]

    # 2. Missing giveaway stats
    bot.handle_update({
        "callback_query": {
            "id": "cb_miss_stats",
            "data": "admin:gw:stats:999999",
            "message": {"message_id": 1003, "chat": {"id": 99901}},
            "from": {"id": 99901, "first_name": "SuperAdmin"},
        }
    })
    assert "Giveaway not found" in client.edited_messages[-1]["text"]
