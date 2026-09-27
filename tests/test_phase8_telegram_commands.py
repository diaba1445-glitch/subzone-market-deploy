"""tests/test_phase8_telegram_commands.py

Phase 8 — Customer Economy Experience & Telegram Commands:
Automated test suite verifying command routing and Mini App deep link generation:
  - /wallet   -> SubZone Wallet Mini App deep link ({miniapp_url}/wallet)
  - /tickets  -> Lucky Tickets Mini App deep link ({miniapp_url}/tickets)
  - /luck     -> Luck Arena Mini App deep link ({miniapp_url}/luck)
  - /payments -> Legacy payment methods instructions (Strict Regression Invariant)
  - /account, /profile -> Account overview
  - /referral -> Referral hub
  - Callback queries: 'wallet', 'tickets', 'luck', 'payments'
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import CustomerTicketBalance, User, UserWallet
from app.telegram import TelegramBot, TelegramClient


@pytest.fixture
def bot_test_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    customer = User(
        id=101,
        telegram_user_id=777888999,
        first_name="TelegramCustomer",
        username="tg_customer",
    )
    session.add(customer)

    wallet = UserWallet(
        id=201,
        customer_id=101,
        currency="EGP",
        balance=Decimal("1250.50"),
        locked_balance=Decimal("100.00"),
        total_earned=Decimal("1350.50"),
        total_spent=Decimal("0.00"),
        next_sequence=1,
    )
    session.add(wallet)

    tickets = CustomerTicketBalance(
        customer_id=101,
        available_tickets=7,
        total_earned_tickets=12,
        total_spent_tickets=5,
        next_sequence=8,
    )
    session.add(tickets)
    session.commit()

    yield session, TestingSessionLocal
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def bot_and_client(bot_test_db):
    session, session_factory = bot_test_db

    settings = Settings(
        telegram_bot_token="fake:token",
        telegram_miniapp_url="https://market.subzone.store",
        admin_telegram_ids=[999999],
    )

    mock_client = MagicMock(spec=TelegramClient)
    bot = TelegramBot(settings=settings, client=mock_client, db_factory=session_factory)

    return bot, mock_client, session, settings


def test_command_wallet_deep_link(bot_and_client):
    """/wallet command displays wallet balance and provides Mini App deep link."""
    bot, mock_client, session, settings = bot_and_client

    user = {"id": 777888999, "first_name": "TelegramCustomer", "language_code": "ar"}
    bot._handle_command(session, chat_id=777888999, user=user, text="/wallet")

    mock_client.send_message.assert_called_once()
    args, kwargs = mock_client.send_message.call_args
    chat_id, text = args[0], args[1]
    reply_markup = kwargs.get("reply_markup") or (args[2] if len(args) > 2 else None)

    assert chat_id == 777888999
    assert "1250.50 EGP" in text
    assert "100.00 EGP" in text
    assert "محفظة سب زون الرقمية" in text

    # Verify Mini App deep link in reply keyboard
    assert reply_markup is not None
    inline_keyboard = reply_markup.get("inline_keyboard", [])
    expected_wallet_url = f"{settings.get_effective_miniapp_url()}/wallet"
    found_wallet_btn = False
    for row in inline_keyboard:
        for btn in row:
            if "web_app" in btn and btn["web_app"].get("url") == expected_wallet_url:
                found_wallet_btn = True
                assert "المحفظة" in btn.get("text", "")
    assert found_wallet_btn, f"Expected Mini App deep link button to {expected_wallet_url}"


def test_command_tickets_deep_link(bot_and_client):
    """/tickets command displays tickets balance and provides Mini App deep link."""
    bot, mock_client, session, settings = bot_and_client

    user = {"id": 777888999, "first_name": "TelegramCustomer", "language_code": "ar"}
    bot._handle_command(session, chat_id=777888999, user=user, text="/tickets")

    mock_client.send_message.assert_called_once()
    args, kwargs = mock_client.send_message.call_args
    chat_id, text = args[0], args[1]
    reply_markup = kwargs.get("reply_markup") or (args[2] if len(args) > 2 else None)

    assert chat_id == 777888999
    assert "7 تذكرة" in text

    # Verify Mini App deep link in reply keyboard
    assert reply_markup is not None
    inline_keyboard = reply_markup.get("inline_keyboard", [])
    expected_tickets_url = f"{settings.get_effective_miniapp_url()}/tickets"
    found_tickets_btn = False
    for row in inline_keyboard:
        for btn in row:
            if "web_app" in btn and btn["web_app"].get("url") == expected_tickets_url:
                found_tickets_btn = True
                assert "تذاكر" in btn.get("text", "")
    assert found_tickets_btn, f"Expected Mini App deep link button to {expected_tickets_url}"


def test_command_luck_deep_link(bot_and_client):
    """/luck command displays Luck Arena introduction and provides Mini App deep link."""
    bot, mock_client, session, settings = bot_and_client

    user = {"id": 777888999, "first_name": "TelegramCustomer", "language_code": "ar"}
    bot._handle_command(session, chat_id=777888999, user=user, text="/luck")

    mock_client.send_message.assert_called_once()
    args, kwargs = mock_client.send_message.call_args
    chat_id, text = args[0], args[1]
    reply_markup = kwargs.get("reply_markup") or (args[2] if len(args) > 2 else None)

    assert chat_id == 777888999
    assert "ساحة سحوبات الحظ" in text

    # Verify Mini App deep link in reply keyboard
    assert reply_markup is not None
    inline_keyboard = reply_markup.get("inline_keyboard", [])
    expected_luck_url = f"{settings.get_effective_miniapp_url()}/luck"
    found_luck_btn = False
    for row in inline_keyboard:
        for btn in row:
            if "web_app" in btn and btn["web_app"].get("url") == expected_luck_url:
                found_luck_btn = True
                assert "ساحة الحظ" in btn.get("text", "")
    assert found_luck_btn, f"Expected Mini App deep link button to {expected_luck_url}"


def test_command_payments_regression_preserves_instructions(bot_and_client):
    """Regression Invariant: /payments must display payment instructions, not the wallet Mini App."""
    bot, mock_client, session, settings = bot_and_client

    user = {"id": 777888999, "first_name": "TelegramCustomer"}
    bot._handle_command(session, chat_id=777888999, user=user, text="/payments")

    mock_client.send_message.assert_called_once()
    args, kwargs = mock_client.send_message.call_args
    chat_id, text = args[0], args[1]
    reply_markup = kwargs.get("reply_markup")

    assert chat_id == 777888999
    assert "Payment Methods" in text
    assert "Vodafone Cash" in text
    assert "Orange Cash" in text
    assert "Etisalat Cash" in text

    # Confirm NO Mini App button to /wallet is sent for /payments
    if reply_markup:
        inline_keyboard = reply_markup.get("inline_keyboard", [])
        expected_wallet_url = f"{settings.get_effective_miniapp_url()}/wallet"
        for row in inline_keyboard:
            for btn in row:
                if "web_app" in btn:
                    assert btn["web_app"].get("url") != expected_wallet_url


def test_command_account_and_referral_preserved(bot_and_client):
    """/account and /referral retain established behavior."""
    bot, mock_client, session, settings = bot_and_client
    user = {"id": 777888999, "first_name": "TelegramCustomer"}

    # /account
    bot._handle_command(session, chat_id=777888999, user=user, text="/account")
    mock_client.send_message.assert_called()
    assert "حسابي" in mock_client.send_message.call_args[0][1] or "Account" in mock_client.send_message.call_args[0][1]

    # /referral
    mock_client.send_message.reset_mock()
    bot._handle_command(session, chat_id=777888999, user=user, text="/referral")
    mock_client.send_message.assert_called()
    assert "دعوة" in mock_client.send_message.call_args[0][1] or "Referral" in mock_client.send_message.call_args[0][1]


def test_callback_queries_wallet_tickets_luck(bot_and_client):
    """Callback queries for 'wallet', 'tickets', 'luck', and 'payments' route to proper views."""
    bot, mock_client, session, settings = bot_and_client
    user = {"id": 777888999, "first_name": "TelegramCustomer"}
    message = {"message_id": 456, "chat": {"id": 777888999}}

    # callback 'wallet'
    cb_wallet = {"id": "cb1", "from": user, "message": message, "data": "wallet"}
    bot._handle_callback(cb_wallet)
    assert mock_client.edit_message_text.called or mock_client.send_message.called
    mock_client.answer_callback_query.assert_called_with("cb1")

    # callback 'tickets'
    mock_client.reset_mock()
    cb_tickets = {"id": "cb2", "from": user, "message": message, "data": "tickets"}
    bot._handle_callback(cb_tickets)
    assert mock_client.edit_message_text.called or mock_client.send_message.called
    mock_client.answer_callback_query.assert_called_with("cb2")

    # callback 'luck'
    mock_client.reset_mock()
    cb_luck = {"id": "cb3", "from": user, "message": message, "data": "luck"}
    bot._handle_callback(cb_luck)
    assert mock_client.edit_message_text.called or mock_client.send_message.called
    mock_client.answer_callback_query.assert_called_with("cb3")

    # callback 'payments'
    mock_client.reset_mock()
    cb_payments = {"id": "cb4", "from": user, "message": message, "data": "payments"}
    bot._handle_callback(cb_payments)
    assert mock_client.edit_message_text.called or mock_client.send_message.called
    mock_client.answer_callback_query.assert_called_with("cb4")
