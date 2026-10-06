"""
Phase 0.9B — Telegram Bot Commands and Menu Button Configuration Tests.

Tests:
1. Public command definitions and structure.
2. Admin command definitions and structure.
3. Public command scope registration (default scope).
4. Admin command scope registration per chat ID.
5. Multiple admin Telegram IDs handling.
6. Empty ADMIN_TELEGRAM_IDS handling.
7. Chat Menu Button configuration (opens commands menu).
8. Command registration error handling & non-crashing behavior.
9. Admin commands remain strictly gated by application authorization (_is_admin).
10. Logging security: tokens and sensitive credentials are never logged or exposed.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.telegram import (
    ADMIN_BOT_COMMANDS,
    PUBLIC_BOT_COMMANDS,
    TelegramApiError,
    TelegramBot,
    TelegramClient,
    configure_bot_commands,
)


class MockTelegramClientForCommands:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.registered_commands: list[dict[str, Any]] = []
        self.menu_button_config: list[dict[str, Any]] = []
        self.fail_commands = False
        self.fail_menu = False

    def set_my_commands(self, commands: list[dict[str, str]], scope: dict[str, Any] | None = None) -> bool:
        if self.fail_commands:
            raise TelegramApiError("Simulated Telegram command error")
        self.registered_commands.append({"commands": commands, "scope": scope})
        return True

    def set_chat_menu_button(self, chat_id: int | None = None, menu_button: dict[str, Any] | None = None) -> bool:
        if self.fail_menu:
            raise TelegramApiError("Simulated Telegram menu error")
        self.menu_button_config.append({"chat_id": chat_id, "menu_button": menu_button})
        return True


def test_public_command_definitions():
    """Verify the 8 required public commands and their descriptions."""
    expected_public = {
        "start": "Open SubZone Store",
        "store": "Browse products",
        "orders": "My orders",
        "payments": "Payment methods",
        "offers": "Promotions",
        "account": "My account",
        "support": "Contact support",
        "help": "Help",
    }
    actual_public = {cmd["command"]: cmd["description"] for cmd in PUBLIC_BOT_COMMANDS}
    assert actual_public == expected_public
    assert len(PUBLIC_BOT_COMMANDS) == 8


def test_admin_command_definitions():
    """Verify admin commands include all public commands plus the 14 admin commands."""
    expected_admin_extra = {
        "admin": "Open admin control panel",
        "pricing": "View pricing settings",
        "changeprice": "Change product price",
        "setmarkup": "Set default markup percentage",
        "setminprofit": "Set minimum profit",
        "setgatewayfee": "Set estimated gateway fee",
        "setriskreserve": "Set risk reserve",
        "setprice": "Set product selling price",
        "clearprice": "Remove product price override",
        "priceinfo": "View product pricing details",
        "sync": "Sync product catalog",
        "hideproduct": "Hide product from customer store",
        "showproduct": "Show product in customer store",
        "reorderproducts": "Reorder product display order",
        "export_sales": "Export sales report to Excel",
        "broadcast": "Broadcast message to all users",
    }
    actual_admin = {cmd["command"]: cmd["description"] for cmd in ADMIN_BOT_COMMANDS}
    for cmd, desc in expected_admin_extra.items():
        assert cmd in actual_admin
        assert actual_admin[cmd] == desc
    assert len(ADMIN_BOT_COMMANDS) == 24



def test_configure_bot_commands_public_and_admin_scopes():
    """Verify default scope gets public commands and admin chat scope gets admin commands."""
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[1001, 1002],
    )
    client = MockTelegramClientForCommands(settings)
    report = configure_bot_commands(settings, client)

    assert report["configured"] is True
    assert report["public_commands_registered"] is True
    assert report["admin_commands_registered"] is True
    assert report["admin_scopes_count"] == 2
    assert report["menu_button_configured"] is True
    assert len(report["errors"]) == 0

    # 1 call for default scope + 2 calls for the 2 admins = 3 calls
    assert len(client.registered_commands) == 3

    # Call 1: Default public scope
    call1 = client.registered_commands[0]
    assert call1["scope"] == {"type": "default"}
    assert len(call1["commands"]) == 8

    # Call 2: Admin 1001 chat scope
    call2 = client.registered_commands[1]
    assert call2["scope"] == {"type": "chat", "chat_id": 1001}
    assert len(call2["commands"]) == 24

    # Call 3: Admin 1002 chat scope
    call3 = client.registered_commands[2]
    assert call3["scope"] == {"type": "chat", "chat_id": 1002}
    assert len(call3["commands"]) == 24

    # Menu button call (defaults to web_app pointing to effective miniapp url)
    assert len(client.menu_button_config) == 1
    assert client.menu_button_config[0]["menu_button"] == {
        "type": "web_app",
        "text": "Store",
        "web_app": {"url": "https://admin-dashboard-production-62ce.up.railway.app/market"},
    }


def test_configure_bot_commands_fallback_to_commands_menu():
    """When neither telegram_miniapp_url nor admin_dashboard_url is available, menu button falls back to commands."""
    settings = Settings(
        telegram_bot_token="test:token",
        admin_dashboard_url="",
        telegram_miniapp_url="",
    )
    client = MockTelegramClientForCommands(settings)
    report = configure_bot_commands(settings, client)
    assert report["configured"] is True
    assert report["menu_button_configured"] is True
    assert client.menu_button_config[0]["menu_button"] == {"type": "commands"}


def test_configure_bot_commands_empty_admin_ids():
    """When no admin IDs are configured, public commands & menu button still register cleanly."""
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[],
    )
    client = MockTelegramClientForCommands(settings)
    report = configure_bot_commands(settings, client)

    assert report["configured"] is True
    assert report["public_commands_registered"] is True
    assert report["admin_commands_registered"] is False
    assert report["admin_scopes_count"] == 0
    assert report["menu_button_configured"] is True
    assert len(report["errors"]) == 0

    assert len(client.registered_commands) == 1
    assert client.registered_commands[0]["scope"] == {"type": "default"}


def test_configure_bot_commands_no_token():
    """When token is not set, configure_bot_commands returns without error."""
    settings = Settings(telegram_bot_token="")
    report = configure_bot_commands(settings)
    assert report["configured"] is False


def test_configure_bot_commands_safe_failure_handling():
    """Simulated API failures do not raise exceptions and are captured in the report."""
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[1001],
    )
    client = MockTelegramClientForCommands(settings)
    client.fail_commands = True
    client.fail_menu = True

    report = configure_bot_commands(settings, client)
    assert report["configured"] is True
    assert report["public_commands_registered"] is False
    assert report["menu_button_configured"] is False
    assert len(report["errors"]) == 3  # public, admin, menu


def test_admin_authorization_remains_enforced_for_non_admins():
    """Even if an unauthorized user manually sends an admin command, the application blocks it."""
    bot, client = _make_bot_and_client("999001")

    # Unauthorized user (ID: 123456) tries to execute /pricing
    update = {
        "update_id": 999,
        "message": {
            "message_id": 1,
            "from": {"id": 123456, "first_name": "Attacker"},
            "chat": {"id": 123456},
            "text": "/pricing",
        }
    }
    bot.handle_update(update)

    # Bot should NOT return pricing settings; it should fall back to store home view
    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "Global Pricing Settings" not in reply
    assert "SubZone Store" in reply


def test_token_redacted_in_logging():
    """Verify that JsonFormatter redacts Telegram token URLs from log output."""
    from app.logging_config import JsonFormatter
    import logging

    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="test_logger",
        level=logging.INFO,
        pathname="test.py",
        lineno=10,
        msg="Request failed: https://api.telegram.org/bot123456789:ABCdefGHIjklMNO/sendMessage",
        args=(),
        exc_info=None,
    )
    formatted = formatter.format(record)
    assert "123456789:ABCdefGHIjklMNO" not in formatted
    assert "/bot[REDACTED]/sendMessage" in formatted


# ---------------------------------------------------------------------------
# Admin ID parsing tests (config.py parse_admin_ids)
# ---------------------------------------------------------------------------

def test_parse_admin_ids_plain_integer():
    """Plain integer string parses correctly."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="1042835341")
    assert s.admin_telegram_ids == [1042835341]


def test_parse_admin_ids_bare_integer():
    """Bare int input (pydantic_settings may coerce env string to int for list[int] fields).
    Must be wrapped into a list, not returned as-is (which would crash pydantic validation).
    This reproduces the production bug where ADMIN_TELEGRAM_IDS=1042835341 caused
    'Input should be a valid list' ValidationError.
    """
    s = Settings(telegram_bot_token="", admin_telegram_ids=1042835341)
    assert s.admin_telegram_ids == [1042835341]


def test_parse_admin_ids_bracketed_format():
    """Bracketed format [id] no longer crashes — brackets are stripped."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="[1042835341]")
    assert s.admin_telegram_ids == [1042835341]


def test_parse_admin_ids_comma_separated():
    """Comma-separated IDs all parse correctly."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="111,222,333")
    assert s.admin_telegram_ids == [111, 222, 333]


def test_parse_admin_ids_whitespace_around_ids():
    """Whitespace around individual IDs is stripped."""
    s = Settings(telegram_bot_token="", admin_telegram_ids=" 111 , 222 , 333 ")
    assert s.admin_telegram_ids == [111, 222, 333]


def test_parse_admin_ids_empty_string_returns_empty():
    """Empty string → empty list (all users are non-admins)."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="")
    assert s.admin_telegram_ids == []


def test_parse_admin_ids_none_returns_empty():
    """None → empty list."""
    s = Settings(telegram_bot_token="", admin_telegram_ids=None)
    assert s.admin_telegram_ids == []


def test_parse_admin_ids_malformed_token_skipped_safely():
    """Non-numeric token does not crash startup — it is skipped with a warning."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="abc,123456,!!!")
    assert s.admin_telegram_ids == [123456]


def test_parse_admin_ids_bracketed_comma_separated():
    """Bracketed comma-separated IDs: [111,222] → [111, 222]."""
    s = Settings(telegram_bot_token="", admin_telegram_ids="[111,222]")
    assert s.admin_telegram_ids == [111, 222]


# ---------------------------------------------------------------------------
# _is_admin() — authorization logic tests
# ---------------------------------------------------------------------------

def _make_bot_and_client(admin_ids_str: str):
    """Helper: create a TelegramBot with given admin IDs and a mock client."""
    from tests.test_telegram_ui import MockTelegramClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db import Base

    settings = Settings(telegram_bot_token="test:token", admin_telegram_ids=admin_ids_str)
    client = MockTelegramClient()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    bot = TelegramBot(settings, client, db_factory=Session)
    return bot, client


def _send_command(bot: TelegramBot, user_id: int, chat_id: int, command: str) -> list:
    """Helper: fire a command update and return the messages sent."""
    from tests.test_telegram_ui import MockTelegramClient
    # Replace client with fresh one to capture messages from this call only
    client = MockTelegramClient()
    bot.client = client
    bot.handle_update({
        "update_id": 1,
        "message": {
            "message_id": 1,
            "from": {"id": user_id, "first_name": "Tester"},
            "chat": {"id": chat_id},
            "text": command,
        }
    })
    return client.sent_messages


def test_is_admin_configured_admin_is_authorized():
    """The configured admin user ID is recognized as admin."""
    bot, _ = _make_bot_and_client("999001")
    assert bot._is_admin(999001) is True


def test_is_admin_non_admin_is_rejected():
    """A user whose ID is not in the list is not admin."""
    bot, _ = _make_bot_and_client("999001")
    assert bot._is_admin(123456) is False


def test_is_admin_multiple_admins_all_authorized():
    """Multiple configured admin IDs are all recognized."""
    bot, _ = _make_bot_and_client("111,222,333")
    assert bot._is_admin(111) is True
    assert bot._is_admin(222) is True
    assert bot._is_admin(333) is True
    assert bot._is_admin(444) is False


def test_is_admin_empty_config_no_admins():
    """Empty ADMIN_TELEGRAM_IDS → no one is admin."""
    bot, _ = _make_bot_and_client("")
    assert bot._is_admin(999001) is False
    assert bot._is_admin(0) is False


def test_is_admin_uses_user_id_not_chat_id():
    """Admin check uses from.id (user ID), not chat.id (chat ID).

    In a private Telegram chat these are the same, but in groups they differ.
    This test verifies the authorization check uses the sender's user ID,
    not the chat's ID.
    """
    ADMIN_USER_ID = 999001
    DIFFERENT_CHAT_ID = 888888   # e.g. a group chat ID

    bot, _ = _make_bot_and_client(str(ADMIN_USER_ID))

    # Authorization must use user_id, not chat_id
    assert bot._is_admin(ADMIN_USER_ID) is True      # correct: user ID
    assert bot._is_admin(DIFFERENT_CHAT_ID) is False  # chat ID must NOT grant access

    # Send command where user_id ≠ chat_id (simulates group chat)
    msgs = _send_command(bot, user_id=ADMIN_USER_ID, chat_id=DIFFERENT_CHAT_ID, command="/pricing")
    reply = msgs[0]["text"]
    assert "Global Pricing Settings" in reply, (
        "Admin whose user_id is authorized must access /pricing even when chat_id differs"
    )


def test_admin_command_pricing_authorized():
    """/pricing shows settings for admin."""
    bot, _ = _make_bot_and_client("999001")
    msgs = _send_command(bot, user_id=999001, chat_id=999001, command="/pricing")
    assert any("Global Pricing Settings" in m["text"] for m in msgs)


def test_admin_command_pricing_blocked_for_non_admin():
    """/pricing falls through to store home for non-admin."""
    bot, _ = _make_bot_and_client("999001")
    msgs = _send_command(bot, user_id=123456, chat_id=123456, command="/pricing")
    assert all("Global Pricing Settings" not in m["text"] for m in msgs)
    assert any("SubZone Store" in m["text"] for m in msgs)


@pytest.mark.parametrize("command", [
    "/admin",
    "/pricing",
    "/setmarkup 20",
    "/setminprofit 10",
    "/setgatewayfee 3",
    "/setriskreserve 5",
    "/hideproduct",
    "/showproduct",
    "/sync",
    "/clearprice 1",
    "/priceinfo 1",
    "/changeprice",
    "/reorderproducts",
    "/export_sales",
    "/broadcast",
])
def test_all_admin_commands_blocked_for_non_admin(command):
    """Every admin command silently shows the store to non-admin users."""
    bot, _ = _make_bot_and_client("999001")
    msgs = _send_command(bot, user_id=123456, chat_id=123456, command=command)
    # Must not expose any admin content; must show store instead
    all_text = " ".join(m["text"] for m in msgs)
    assert "SubZone Store" in all_text, (
        f"Command {command!r}: non-admin must see store home, got: {all_text[:200]}"
    )


def test_start_deep_link_product(db):
    """Verify /start prod_<id> renders direct Mini App product launcher card."""
    from app.models import Product
    from decimal import Decimal

    prod = Product(
        supplier_product_id="test-chatgpt-1",
        name="ChatGPT Plus 1 Month",
        custom_name="ChatGPT Plus 1 Month",
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)

    bot, client = _make_bot_and_client("999001")
    user = {"id": 123456, "first_name": "Customer"}
    bot._handle_command(db, chat_id=123456, user=user, text=f"/start prod_{prod.id}")

    assert len(client.sent_messages) == 1
    sent = client.sent_messages[0]
    assert "ChatGPT Plus 1 Month" in sent["text"]
    assert "150.00 EGP" in sent["text"]

    # Verify inline button has direct web_app link
    kb = sent["reply_markup"]["inline_keyboard"]
    button = kb[0][0]
    assert "web_app" in button
    assert f"product_id={prod.id}" in button["web_app"]["url"]


def test_start_deep_link_referral(db):
    """Verify /start referral renders Referral Hub with direct Mini App button."""
    bot, client = _make_bot_and_client("999002")
    user = {"id": 123457, "first_name": "ReferralTester"}
    bot._handle_command(db, chat_id=123457, user=user, text="/start referral")

    assert len(client.sent_messages) == 1
    sent = client.sent_messages[0]
    assert "Invite Friends" in sent["text"]
    assert "Your Personal Invite Link" in sent["text"]

    # Verify buttons contain direct Mini App button
    kb = sent["reply_markup"]["inline_keyboard"]
    all_btns = [btn for row in kb for btn in row]
    miniapp_btns = [b for b in all_btns if "web_app" in b and "tab=referral" in b["web_app"]["url"]]
    assert len(miniapp_btns) >= 1



