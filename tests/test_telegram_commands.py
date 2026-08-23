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
    """Verify admin commands include all public commands plus the 13 admin commands."""
    expected_admin_extra = {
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
    }
    actual_admin = {cmd["command"]: cmd["description"] for cmd in ADMIN_BOT_COMMANDS}
    for cmd, desc in expected_admin_extra.items():
        assert cmd in actual_admin
        assert actual_admin[cmd] == desc
    assert len(ADMIN_BOT_COMMANDS) == 21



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
    assert len(call2["commands"]) == 21

    # Call 3: Admin 1002 chat scope
    call3 = client.registered_commands[2]
    assert call3["scope"] == {"type": "chat", "chat_id": 1002}
    assert len(call3["commands"]) == 21

    # Menu button call
    assert len(client.menu_button_config) == 1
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
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[999001],
    )
    from tests.test_telegram_ui import MockTelegramClient
    client = MockTelegramClient()
    bot = TelegramBot(settings, client)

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
