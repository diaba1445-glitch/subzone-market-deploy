"""tests/test_promotions_management.py

Comprehensive test suite for the Admin Promotions Section Editor:
- Admin menu integration & authorization enforcement
- PromotionsService unit behavior (get_text, is_customized, update_text, reset_text)
- Full interactive Telegram workflow (edit -> text -> preview -> confirm -> customer screen)
- Input validation (empty, whitespace, max length, special characters)
- Cancellation at prompt and preview stages
- Reset to default behavior and UI button presence
- AuditLog recording with admin user ID
- Persistence across sessions and re-instantiation
- End-to-end integration scenario
"""
from __future__ import annotations

import time
from decimal import Decimal
import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog, PromotionsSettings, User
from app.services.promotions_service import DEFAULT_PROMOTIONS_TEXT, MAX_PROMOTIONS_TEXT_LENGTH, PromotionsService
from app.telegram import TelegramBot
from tests.conftest import MockTelegramClient


@pytest.fixture()
def admin_user_id() -> int:
    return 999001


@pytest.fixture()
def customer_user_id() -> int:
    return 555001


@pytest.fixture()
def custom_settings(admin_user_id: int) -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        admin_telegram_ids=[admin_user_id],
        support_username="subzone_support",
    )


@pytest.fixture()
def bot_and_client(db, custom_settings: Settings):
    client = MockTelegramClient()
    bot = TelegramBot(custom_settings, client, db_factory=lambda: db)
    return bot, client


# ===========================================================================
# 1. Admin Menu Integration
# ===========================================================================

def test_admin_menu_contains_promotions_button(db, custom_settings, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    bot.handle_update({
        "update_id": 1,
        "message": {
            "message_id": 100,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id, "username": "admin_user"},
            "text": "/admin",
        },
    })
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "🛠️ Admin Control Panel" in msg["text"]
    keyboard = msg["reply_markup"]["inline_keyboard"]
    callbacks = [btn["callback_data"] for row in keyboard for btn in row]
    assert "admin:promotions" in callbacks
    # Verify button label
    promotions_btn = next(btn for row in keyboard for btn in row if btn["callback_data"] == "admin:promotions")
    assert "🏷️ Promotions" in promotions_btn["text"]


# ===========================================================================
# 2. Authorization Enforcement
# ===========================================================================

def test_non_admin_cannot_open_promotions_manager(db, customer_user_id, bot_and_client):
    bot, client = bot_and_client
    bot.handle_update({
        "update_id": 2,
        "callback_query": {
            "id": "cb_promo_unauth",
            "from": {"id": customer_user_id},
            "message": {"message_id": 101, "chat": {"id": customer_user_id}},
            "data": "admin:promotions",
        },
    })
    # Non-admin is ignored / redirected to store; no promotions manager displayed
    for msg in client.sent_messages + client.edited_messages:
        assert "🏷️ Promotions Manager" not in msg.get("text", "")


def test_non_admin_cannot_trigger_edit_callback(db, customer_user_id, bot_and_client):
    bot, client = bot_and_client
    bot.handle_update({
        "update_id": 3,
        "callback_query": {
            "id": "cb_edit_unauth",
            "from": {"id": customer_user_id},
            "message": {"message_id": 102, "chat": {"id": customer_user_id}},
            "data": "admin:promotions:edit",
        },
    })
    assert customer_user_id not in bot._admin_states
    for msg in client.sent_messages + client.edited_messages:
        assert "Edit Promotions Text" not in msg.get("text", "")


def test_non_admin_cannot_trigger_confirm_callback(db, customer_user_id, bot_and_client):
    bot, client = bot_and_client
    # Artificially set a state to test callback defense
    bot._admin_states[customer_user_id] = {"action": "confirm_promotions_text", "text": "Hacked promo"}
    bot.handle_update({
        "update_id": 4,
        "callback_query": {
            "id": "cb_confirm_unauth",
            "from": {"id": customer_user_id},
            "message": {"message_id": 103, "chat": {"id": customer_user_id}},
            "data": "admin:promotions:confirm",
        },
    })
    service = PromotionsService(db)
    assert service.get_text() == DEFAULT_PROMOTIONS_TEXT
    assert not service.is_customized()


def test_non_admin_cannot_trigger_reset_callback(db, customer_user_id, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    service = PromotionsService(db)
    service.update_text("Special discount for VIPs!", admin_user_id=admin_user_id)
    assert service.is_customized()

    bot.handle_update({
        "update_id": 5,
        "callback_query": {
            "id": "cb_reset_unauth",
            "from": {"id": customer_user_id},
            "message": {"message_id": 104, "chat": {"id": customer_user_id}},
            "data": "admin:promotions:reset",
        },
    })
    # Must still be customized, reset rejected
    assert service.get_text() == "Special discount for VIPs!"


# ===========================================================================
# 3. Default Behavior & Canonical Source of Truth
# ===========================================================================

def test_customer_show_offers_renders_canonical_default(db, customer_user_id, bot_and_client):
    bot, client = bot_and_client
    bot.handle_update({
        "update_id": 6,
        "message": {
            "message_id": 105,
            "chat": {"id": customer_user_id},
            "from": {"id": customer_user_id},
            "text": "/offers",
        },
    })
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert msg["text"] == DEFAULT_PROMOTIONS_TEXT
    assert "🏷️ Special Offers & Promotions" in msg["text"]


def test_promotions_manager_renders_default_status(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    bot.handle_update({
        "update_id": 7,
        "callback_query": {
            "id": "cb_promo_view",
            "from": {"id": admin_user_id},
            "message": {"message_id": 106, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })
    msg = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
    assert "🏷️ Promotions Manager" in msg["text"]
    assert "Status: Default" in msg["text"]
    assert DEFAULT_PROMOTIONS_TEXT in msg["text"]
    # Verify Reset button is NOT shown when in default state
    keyboard = msg["reply_markup"]["inline_keyboard"]
    callbacks = [btn["callback_data"] for row in keyboard for btn in row]
    assert "admin:promotions:edit" in callbacks
    assert "admin:promotions:reset" not in callbacks
    assert "admin_menu" in callbacks


# ===========================================================================
# 4. Interactive Editing Workflow
# ===========================================================================

def test_admin_edit_promotions_flow_success(db, admin_user_id, customer_user_id, bot_and_client):
    bot, client = bot_and_client

    # 1. Open promotions manager
    bot.handle_update({
        "update_id": 10,
        "callback_query": {
            "id": "cb_promo_1",
            "from": {"id": admin_user_id},
            "message": {"message_id": 200, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })

    # 2. Tap Edit Text
    bot.handle_update({
        "update_id": 11,
        "callback_query": {
            "id": "cb_promo_2",
            "from": {"id": admin_user_id},
            "message": {"message_id": 200, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:edit",
        },
    })
    assert bot._admin_states.get(admin_user_id, {}).get("action") == "awaiting_promotions_text"
    prompt_msg = client.edited_messages[-1]
    assert "Edit Promotions Text" in prompt_msg["text"]

    # 3. Send new promotions message
    new_promo = (
        "🔥 FLASH SALE WEEKEND 🔥\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "• 50% OFF all ChatGPT Plus accounts\n"
        "• Gemini Advanced 1 Year for 299 EGP\n\n"
        "⚡ Instant Delivery via Telegram!"
    )
    bot.handle_update({
        "update_id": 12,
        "message": {
            "message_id": 201,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id},
            "text": new_promo,
        },
    })

    # 4. Verify preview message
    assert bot._admin_states.get(admin_user_id, {}).get("action") == "confirm_promotions_text"
    assert bot._admin_states.get(admin_user_id, {}).get("text") == new_promo
    preview_msg = client.sent_messages[-1]
    assert "🏷️ <b>Promotions Preview</b>" in preview_msg["text"]
    assert new_promo in preview_msg["text"]
    preview_kb = preview_msg["reply_markup"]["inline_keyboard"]
    preview_cbs = [btn["callback_data"] for row in preview_kb for btn in row]
    assert "admin:promotions:confirm" in preview_cbs
    assert "admin:promotions" in preview_cbs

    # 5. Confirm and save
    bot.handle_update({
        "update_id": 13,
        "callback_query": {
            "id": "cb_promo_3",
            "from": {"id": admin_user_id},
            "message": {"message_id": 202, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:confirm",
        },
    })
    # State cleared
    assert admin_user_id not in bot._admin_states

    # Verify DB persistence
    service = PromotionsService(db)
    assert service.is_customized() is True
    assert service.get_text() == new_promo

    # 6. Verify customer viewing /offers or 'offers' callback receives new text immediately
    client.sent_messages.clear()
    bot.handle_update({
        "update_id": 14,
        "message": {
            "message_id": 300,
            "chat": {"id": customer_user_id},
            "from": {"id": customer_user_id},
            "text": "/promotions",
        },
    })
    customer_msg = client.sent_messages[-1]
    assert customer_msg["text"] == new_promo


# ===========================================================================
# 5. Input Validation
# ===========================================================================

def test_empty_promotions_text_rejected(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    bot._admin_states[admin_user_id] = {"action": "awaiting_promotions_text", "created_at": time.time()}

    bot.handle_update({
        "update_id": 20,
        "message": {
            "message_id": 210,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id},
            "text": "   \n\t   ",
        },
    })
    # State remains awaiting_promotions_text
    assert bot._admin_states.get(admin_user_id, {}).get("action") == "awaiting_promotions_text"
    last_msg = client.sent_messages[-1]
    assert "⚠️ Promotions text cannot be empty" in last_msg["text"]


def test_over_limit_promotions_text_rejected(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    bot._admin_states[admin_user_id] = {"action": "awaiting_promotions_text", "created_at": time.time()}
    oversized_text = "A" * (MAX_PROMOTIONS_TEXT_LENGTH + 100)

    bot.handle_update({
        "update_id": 21,
        "message": {
            "message_id": 211,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id},
            "text": oversized_text,
        },
    })
    assert bot._admin_states.get(admin_user_id, {}).get("action") == "awaiting_promotions_text"
    last_msg = client.sent_messages[-1]
    assert "⚠️ Promotions text is too long" in last_msg["text"]


def test_service_validation_raises_on_invalid_inputs(db):
    service = PromotionsService(db)
    with pytest.raises(ValueError, match="empty or whitespace"):
        service.update_text("   ")

    with pytest.raises(ValueError, match="exceeds maximum length"):
        service.update_text("x" * (MAX_PROMOTIONS_TEXT_LENGTH + 1))


def test_special_characters_and_emojis_preserved(db, admin_user_id):
    service = PromotionsService(db)
    special_text = "🎉 Big Deal! 💎 100% Guaranteed <VIP> & 'Premium' #1\nhttps://subzone.store?ref=123"
    saved = service.update_text(special_text, admin_user_id=admin_user_id)
    assert saved == special_text
    assert service.get_text() == special_text


# ===========================================================================
# 6. Cancellation Behavior
# ===========================================================================

def test_cancel_from_input_prompt_clears_state(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    bot._admin_states[admin_user_id] = {"action": "awaiting_promotions_text", "created_at": time.time()}

    bot.handle_update({
        "update_id": 30,
        "callback_query": {
            "id": "cb_cancel_1",
            "from": {"id": admin_user_id},
            "message": {"message_id": 220, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })
    assert admin_user_id not in bot._admin_states
    msg = client.edited_messages[-1]
    assert "🏷️ Promotions Manager" in msg["text"]


def test_cancel_from_preview_discards_pending_text(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    service = PromotionsService(db)
    service.update_text("Initial original promo", admin_user_id=admin_user_id)

    bot._admin_states[admin_user_id] = {
        "action": "confirm_promotions_text",
        "text": "Unwanted draft promo",
        "created_at": time.time(),
    }

    bot.handle_update({
        "update_id": 31,
        "callback_query": {
            "id": "cb_cancel_2",
            "from": {"id": admin_user_id},
            "message": {"message_id": 221, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })
    assert admin_user_id not in bot._admin_states
    # Persisted promo text remains unchanged
    assert service.get_text() == "Initial original promo"


def test_stale_confirm_callback_without_state_handled_gracefully(db, admin_user_id, bot_and_client):
    bot, client = bot_and_client
    # No state in _admin_states
    bot.handle_update({
        "update_id": 32,
        "callback_query": {
            "id": "cb_stale_confirm",
            "from": {"id": admin_user_id},
            "message": {"message_id": 222, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:confirm",
        },
    })
    msg = client.edited_messages[-1]
    assert "⚠️ Promotion edit session expired or invalid" in msg["text"]


# ===========================================================================
# 7. Reset to Default Workflow
# ===========================================================================

def test_reset_removes_custom_override_and_restores_default(db, admin_user_id, customer_user_id, bot_and_client):
    bot, client = bot_and_client
    service = PromotionsService(db)
    service.update_text("Temporary promo", admin_user_id=admin_user_id)
    assert service.is_customized() is True

    # 1. Open promotions manager — verify Reset button is present
    bot.handle_update({
        "update_id": 40,
        "callback_query": {
            "id": "cb_promo_view_custom",
            "from": {"id": admin_user_id},
            "message": {"message_id": 230, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })
    msg = client.edited_messages[-1]
    assert "Status: Customized" in msg["text"]
    keyboard = msg["reply_markup"]["inline_keyboard"]
    callbacks = [btn["callback_data"] for row in keyboard for btn in row]
    assert "admin:promotions:reset" in callbacks

    # 2. Press Reset to Default
    bot.handle_update({
        "update_id": 41,
        "callback_query": {
            "id": "cb_promo_reset",
            "from": {"id": admin_user_id},
            "message": {"message_id": 230, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:reset",
        },
    })

    # 3. Verify service state
    assert service.is_customized() is False
    assert service.get_text() == DEFAULT_PROMOTIONS_TEXT

    # 4. Verify refreshed view shows Default and no Reset button
    refreshed_msg = client.edited_messages[-1]
    assert "Status: Default" in refreshed_msg["text"]
    refreshed_cbs = [btn["callback_data"] for row in refreshed_msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert "admin:promotions:reset" not in refreshed_cbs

    # 5. Customer view returns to canonical default
    client.sent_messages.clear()
    bot.handle_update({
        "update_id": 42,
        "message": {
            "message_id": 350,
            "chat": {"id": customer_user_id},
            "from": {"id": customer_user_id},
            "text": "/offers",
        },
    })
    assert client.sent_messages[-1]["text"] == DEFAULT_PROMOTIONS_TEXT


# ===========================================================================
# 8. Audit Logging
# ===========================================================================

def test_audit_logs_created_on_update_and_reset(db, admin_user_id):
    service = PromotionsService(db)
    custom_promo = "Audit tested promo text"

    # Update
    service.update_text(custom_promo, admin_user_id=admin_user_id)
    update_log = db.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "PROMOTIONS_TEXT_UPDATED")
        .order_by(AuditLog.id.desc())
    )
    assert update_log is not None
    assert update_log.actor_type == "admin"
    assert update_log.actor_id == str(admin_user_id)
    assert update_log.from_state == "default"
    assert update_log.to_state == f"len:{len(custom_promo)}"
    assert update_log.details.get("customized") is True

    # Reset
    service.reset_text(admin_user_id=admin_user_id)
    reset_log = db.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "PROMOTIONS_TEXT_RESET")
        .order_by(AuditLog.id.desc())
    )
    assert reset_log is not None
    assert reset_log.actor_type == "admin"
    assert reset_log.actor_id == str(admin_user_id)
    assert reset_log.from_state == f"len:{len(custom_promo)}"
    assert reset_log.to_state == "default"


# ===========================================================================
# 9. Persistence & Re-instantiation
# ===========================================================================

def test_persistence_survives_service_reinstantiation(db, admin_user_id):
    svc1 = PromotionsService(db)
    svc1.update_text("Persistent promo text across instances", admin_user_id=admin_user_id)

    # Recreate service with same DB session
    svc2 = PromotionsService(db)
    assert svc2.is_customized() is True
    assert svc2.get_text() == "Persistent promo text across instances"

    # Reset via svc2
    svc2.reset_text(admin_user_id=admin_user_id)

    # Recreate service again
    svc3 = PromotionsService(db)
    assert svc3.is_customized() is False
    assert svc3.get_text() == DEFAULT_PROMOTIONS_TEXT


# ===========================================================================
# 10. Complete End-to-End Lifecycle Scenario
# ===========================================================================

def test_full_promotions_management_lifecycle_e2e(db, admin_user_id, customer_user_id, bot_and_client):
    bot, client = bot_and_client

    # Stage 1: Customer checks promotions initially (Default)
    bot.handle_update({
        "update_id": 50,
        "callback_query": {
            "id": "cb_cust_1",
            "from": {"id": customer_user_id},
            "message": {"message_id": 500, "chat": {"id": customer_user_id}},
            "data": "offers",
        },
    })
    msg1 = client.edited_messages[-1]
    assert msg1["text"] == DEFAULT_PROMOTIONS_TEXT

    # Stage 2: Admin opens /admin -> Promotions -> Edit
    bot.handle_update({
        "update_id": 51,
        "message": {
            "message_id": 501,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id},
            "text": "/admin",
        },
    })
    bot.handle_update({
        "update_id": 52,
        "callback_query": {
            "id": "cb_adm_1",
            "from": {"id": admin_user_id},
            "message": {"message_id": 501, "chat": {"id": admin_user_id}},
            "data": "admin:promotions",
        },
    })
    bot.handle_update({
        "update_id": 53,
        "callback_query": {
            "id": "cb_adm_2",
            "from": {"id": admin_user_id},
            "message": {"message_id": 501, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:edit",
        },
    })

    # Stage 3: Admin enters new text -> Preview -> Confirm
    holiday_promo = "🎄 Holiday Deals: Buy 1 Get 1 Free on all Developer Tools!"
    bot.handle_update({
        "update_id": 54,
        "message": {
            "message_id": 502,
            "chat": {"id": admin_user_id},
            "from": {"id": admin_user_id},
            "text": holiday_promo,
        },
    })
    bot.handle_update({
        "update_id": 55,
        "callback_query": {
            "id": "cb_adm_3",
            "from": {"id": admin_user_id},
            "message": {"message_id": 503, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:confirm",
        },
    })

    # Stage 4: Customer checks promotions (New custom text)
    bot.handle_update({
        "update_id": 56,
        "callback_query": {
            "id": "cb_cust_2",
            "from": {"id": customer_user_id},
            "message": {"message_id": 500, "chat": {"id": customer_user_id}},
            "data": "offers",
        },
    })
    msg2 = client.edited_messages[-1]
    assert msg2["text"] == holiday_promo

    # Stage 5: Admin resets to default
    bot.handle_update({
        "update_id": 57,
        "callback_query": {
            "id": "cb_adm_4",
            "from": {"id": admin_user_id},
            "message": {"message_id": 501, "chat": {"id": admin_user_id}},
            "data": "admin:promotions:reset",
        },
    })

    # Stage 6: Customer checks promotions (Canonical default restored)
    bot.handle_update({
        "update_id": 58,
        "callback_query": {
            "id": "cb_cust_3",
            "from": {"id": customer_user_id},
            "message": {"message_id": 500, "chat": {"id": customer_user_id}},
            "data": "offers",
        },
    })
    msg3 = client.edited_messages[-1]
    assert msg3["text"] == DEFAULT_PROMOTIONS_TEXT
