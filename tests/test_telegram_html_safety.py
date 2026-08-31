"""tests/test_telegram_html_safety.py

F-8 and HTML escape regression tests.

1. TelegramClient unit tests — verify that the ACTUAL outgoing Telegram API
   payload contains parse_mode="HTML" for both send_message and
   edit_message_text.  Tests mock the underlying httpx.Client.post() call
   and inspect the JSON body that would be sent to the Telegram API.

2. Hostile-value regression tests — verify that dynamic values containing
   HTML special characters (<, >, &, quotes) are properly escaped before
   interpolation, so:
     a. The surrounding <b> / <i> HTML structure remains syntactically valid.
     b. Dynamic content is rendered as literal text (not injected HTML).
     c. No unescaped < or > appear adjacent to a dynamic value inside an
        HTML tag context.
"""
from __future__ import annotations

import html
import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch, call

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    Giveaway,
    GiveawayTicket,
    Product,
    Provider,
    User,
)
from app.services.giveaway_service import GiveawayService
from app.telegram import TelegramApiError, TelegramClient, TelegramBot


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_ok_response(result: Any = None) -> MagicMock:
    """Build a mock httpx response that Telegram's _call() treats as OK."""
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"ok": True, "result": result or {}}
    return resp


# ===========================================================================
# F-8: TelegramClient API payload tests
# ===========================================================================

class TestTelegramClientParseMode:
    """Verify parse_mode='HTML' is present in every outgoing API payload."""

    @pytest.fixture(autouse=True)
    def _unmock_client_call(self, monkeypatch):
        from tests.conftest import _ORIG_TELEGRAM_CALL
        if _ORIG_TELEGRAM_CALL:
            monkeypatch.setattr(TelegramClient, "_call", _ORIG_TELEGRAM_CALL)

    def _make_client(self) -> TelegramClient:
        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:TOKEN",
            insightx_api_key="x",
            insightx_api_base_url="https://mock.api",
        )
        return TelegramClient(settings)

    def test_send_message_payload_contains_parse_mode_html(self):
        """F-8: send_message must include parse_mode='HTML' in the JSON body."""
        client = self._make_client()
        captured: list[dict] = []

        def fake_post(url: str, json: dict, **kwargs):  # noqa: A002
            captured.append(json)
            return _make_ok_response({"message_id": 1, "chat": {"id": 99}})

        with patch.object(client.client, "post", side_effect=fake_post):
            client.send_message(
                telegram_user_id=12345,
                text="<b>Hello</b>",
            )

        assert len(captured) == 1
        payload = captured[0]
        assert "parse_mode" in payload, "parse_mode key must be present in API payload"
        assert payload["parse_mode"] == "HTML", (
            f"Expected parse_mode='HTML', got {payload['parse_mode']!r}"
        )
        assert payload["text"] == "<b>Hello</b>"
        assert payload["chat_id"] == 12345

    def test_send_message_with_markup_payload_contains_parse_mode_html(self):
        """F-8: send_message with reply_markup still includes parse_mode='HTML'."""
        client = self._make_client()
        captured: list[dict] = []

        def fake_post(url: str, json: dict, **kwargs):  # noqa: A002
            captured.append(json)
            return _make_ok_response()

        markup = {"inline_keyboard": [[{"text": "OK", "callback_data": "noop"}]]}
        with patch.object(client.client, "post", side_effect=fake_post):
            client.send_message(
                telegram_user_id=99,
                text="<i>Test</i>",
                reply_markup=markup,
            )

        payload = captured[0]
        assert payload["parse_mode"] == "HTML"
        assert payload["reply_markup"] == markup

    def test_edit_message_text_payload_contains_parse_mode_html(self):
        """F-8: edit_message_text must include parse_mode='HTML' in the JSON body."""
        client = self._make_client()
        captured: list[dict] = []

        def fake_post(url: str, json: dict, **kwargs):  # noqa: A002
            captured.append(json)
            return _make_ok_response()

        with patch.object(client.client, "post", side_effect=fake_post):
            client.edit_message_text(
                chat_id=555,
                message_id=77,
                text="<b>Updated</b>",
            )

        assert len(captured) == 1
        payload = captured[0]
        assert "parse_mode" in payload, "parse_mode key must be in edit_message_text payload"
        assert payload["parse_mode"] == "HTML"
        assert payload["chat_id"] == 555
        assert payload["message_id"] == 77

    def test_send_message_calls_sendmessage_endpoint(self):
        """F-8: send_message must POST to the sendMessage Telegram endpoint."""
        client = self._make_client()
        called_urls: list[str] = []

        def fake_post(url: str, json: dict, **kwargs):  # noqa: A002
            called_urls.append(url)
            return _make_ok_response()

        with patch.object(client.client, "post", side_effect=fake_post):
            client.send_message(1, "hi")

        assert any("sendMessage" in u for u in called_urls)

    def test_edit_message_text_calls_editmessagetext_endpoint(self):
        """F-8: edit_message_text must POST to the editMessageText endpoint."""
        client = self._make_client()
        called_urls: list[str] = []

        def fake_post(url: str, json: dict, **kwargs):  # noqa: A002
            called_urls.append(url)
            return _make_ok_response()

        with patch.object(client.client, "post", side_effect=fake_post):
            client.edit_message_text(1, 1, "hi")

        assert any("editMessageText" in u for u in called_urls)


# ===========================================================================
# Hostile-value regression fixtures
# ===========================================================================

HOSTILE_GW_NAME = 'Gemini <Pro> & "Friends"'
HOSTILE_DESCRIPTION = 'Special </i> <b>offer</b> & more'
HOSTILE_PRODUCT_NAME = 'ChatGPT <Premium> & "Plus"'
HOSTILE_USER_FIRST_NAME = 'Joe <Admin> & Test'


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": len(self.sent_messages) + 1,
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
def html_test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session_ = sessionmaker(bind=engine)
    db = Session_()
    yield db
    db.close()


@pytest.fixture
def html_setup(html_test_db):
    """Set up a giveaway with hostile-value names for HTML escape regression tests."""
    db = html_test_db

    admin_user = User(telegram_user_id=99901, username="admin_html", first_name="SuperAdmin")
    customer_user = User(
        telegram_user_id=55501,
        username="hostile_user",
        first_name=HOSTILE_USER_FIRST_NAME,
    )
    category = Category(name="Streaming", slug="streaming-html")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    db.add_all([admin_user, customer_user, category, provider])
    db.flush()

    product = Product(
        name=HOSTILE_PRODUCT_NAME,
        provider_id=provider.id,
        supplier_product_id="hostile-prod",
        category_id=category.id,
        supplier_cost=Decimal("200.00"),
        customer_price=Decimal("300.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(product)
    db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        admin_telegram_ids=[99901],
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    return {
        "bot": bot,
        "client": client,
        "db": db,
        "settings": settings,
        "product": product,
        "admin_user": admin_user,
        "customer_user": customer_user,
    }


# ---------------------------------------------------------------------------
# HTML safety helper
# ---------------------------------------------------------------------------

def assert_no_unescaped_hostile_chars(text: str, context: str = "") -> None:
    """Assert that known hostile raw strings do not appear verbatim in the message."""
    # Raw unescaped angle brackets adjacent to hostile names must not appear
    assert HOSTILE_GW_NAME not in text, (
        f"{context}: Raw hostile giveaway name leaked into HTML payload: {text!r}"
    )
    assert HOSTILE_DESCRIPTION not in text, (
        f"{context}: Raw hostile description leaked into HTML payload: {text!r}"
    )
    assert HOSTILE_PRODUCT_NAME not in text, (
        f"{context}: Raw hostile product name leaked into HTML payload: {text!r}"
    )


def assert_html_structurally_valid_for_giveaway(text: str, context: str = "") -> None:
    """Verify structural HTML properties: intended tags are present and balanced."""
    # Every <b> opened must be closed
    assert text.count("<b>") == text.count("</b>"), (
        f"{context}: Unbalanced <b> tags. Message: {text!r}"
    )
    # Escaped & must appear as &amp; not raw &amp inside tags
    # The escaped form of & is &amp;
    assert "&amp;" in text or "&" not in text or all(
        c != "&" for c in text.replace("&amp;", "").replace("&lt;", "").replace("&gt;", "").replace("&quot;", "").replace("&#x27;", "")
    ), f"{context}: Unescaped & found outside entity references"


# ===========================================================================
# Regression: _show_giveaways — F-3
# ===========================================================================

def test_show_giveaways_escapes_gw_name(html_setup):
    """F-3: _show_giveaways must HTML-escape gw.name before inserting into <b> tags."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=HOSTILE_GW_NAME,
        product_id=product.id,
        ticket_count=5,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    bot._show_giveaways(chat_id=55501, db=db)
    text = client.sent_messages[-1]["text"]

    # Raw hostile name must NOT appear verbatim
    assert HOSTILE_GW_NAME not in text, f"Raw hostile gw.name leaked: {text!r}"

    # Escaped form must appear
    escaped_name = html.escape(HOSTILE_GW_NAME)
    assert escaped_name in text, f"Escaped gw.name not found in: {text!r}"

    # Structural check: <b> tags must be balanced
    assert text.count("<b>") == text.count("</b>")


# ===========================================================================
# Regression: _show_giveaway_detail — F-2 (description) + F-3 (name)
# ===========================================================================

def test_show_giveaway_detail_escapes_name_and_description(html_setup):
    """F-2 + F-3: _show_giveaway_detail must escape gw.name and gw.description."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]
    customer_user = html_setup["customer_user"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=HOSTILE_GW_NAME,
        product_id=product.id,
        ticket_count=5,
        winner_count=1,
    )
    # Manually set hostile description (service may not expose this directly)
    gw.description = HOSTILE_DESCRIPTION
    db.commit()

    gw_svc.activate_giveaway(gw.id)

    user_payload = {"id": customer_user.telegram_user_id, "first_name": "Joe"}
    bot._show_giveaway_detail(
        chat_id=customer_user.telegram_user_id,
        db=db,
        user=user_payload,
        giveaway_id=gw.id,
    )

    text = client.sent_messages[-1]["text"]

    # Raw hostile strings must NOT appear
    assert HOSTILE_GW_NAME not in text, f"Raw gw.name leaked: {text!r}"
    assert HOSTILE_DESCRIPTION not in text, f"Raw description leaked: {text!r}"

    # Escaped forms must appear
    assert html.escape(HOSTILE_GW_NAME) in text, f"Escaped gw.name missing: {text!r}"
    assert html.escape(HOSTILE_DESCRIPTION) in text, f"Escaped description missing: {text!r}"

    # Structural: <b> balanced
    assert text.count("<b>") == text.count("</b>")

    # Customer must NOT see is_winner or winning ticket markers
    assert "🏆 Winning" not in text
    assert "is_winner" not in text


# ===========================================================================
# Regression: _render_admin_gw_manage — F-1 (description) + F-3 (name)
# ===========================================================================

def test_admin_gw_manage_escapes_description_inside_italic_tag(html_setup):
    """F-1: _render_admin_gw_manage must escape gw.description inside <i> tag."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=HOSTILE_GW_NAME,
        product_id=product.id,
        ticket_count=5,
        winner_count=1,
    )
    gw.description = HOSTILE_DESCRIPTION
    db.commit()

    bot._render_admin_giveaway_detail(chat_id=99901, db=db, giveaway_id=gw.id)
    text = client.sent_messages[-1]["text"]

    # Raw hostile strings must NOT appear
    assert HOSTILE_GW_NAME not in text, f"Raw gw.name leaked: {text!r}"
    assert HOSTILE_DESCRIPTION not in text, f"Raw description leaked into <i>: {text!r}"

    # Escaped forms must appear
    assert html.escape(HOSTILE_GW_NAME) in text
    assert html.escape(HOSTILE_DESCRIPTION) in text

    # Critical: <i> tag structure must be balanced (F-1 core requirement)
    assert text.count("<i>") == text.count("</i>"), (
        f"<i> tags are unbalanced — hostile </i> injection succeeded: {text!r}"
    )

    # <b> tags balanced
    assert text.count("<b>") == text.count("</b>")

    # Product name also escaped
    assert HOSTILE_PRODUCT_NAME not in text
    assert html.escape(HOSTILE_PRODUCT_NAME) in text


# ===========================================================================
# Regression: _render_admin_gw_winners — F-5 (name + u_name)
# ===========================================================================

def test_admin_gw_winners_escapes_name_and_username(html_setup):
    """F-5: _render_admin_gw_winners must escape gw.name and user first_name."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]
    customer_user = html_setup["customer_user"]

    from app.services.giveaway_service import AttemptResultType

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=HOSTILE_GW_NAME,
        product_id=product.id,
        ticket_count=10,
        winner_count=2,
    )
    gw_svc.activate_giveaway(gw.id)

    # Create a real winner using the service
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    result = gw_svc.process_ticket_attempt(gw.id, customer_user.id, winning_ticket.number)
    assert result.type == AttemptResultType.WIN

    db.expire_all()

    bot._render_admin_gw_winners(chat_id=99901, db=db, giveaway_id=gw.id)
    text = client.sent_messages[-1]["text"]

    # Raw hostile strings must NOT appear
    assert HOSTILE_GW_NAME not in text, f"Raw gw.name leaked: {text!r}"
    assert HOSTILE_USER_FIRST_NAME not in text, f"Raw first_name leaked: {text!r}"

    # Escaped forms must appear
    assert html.escape(HOSTILE_GW_NAME) in text
    assert html.escape(HOSTILE_USER_FIRST_NAME) in text

    # <b> balanced
    assert text.count("<b>") == text.count("</b>")


# ===========================================================================
# Regression: ticket pick WIN — F-4 (product.name)
# ===========================================================================

def test_ticket_pick_win_escapes_product_name(html_setup):
    """F-4: WIN screen must HTML-escape product.name in the <b> tag."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]
    customer_user = html_setup["customer_user"]

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Safe GW Name",
        product_id=product.id,
        ticket_count=10,
        winner_count=5,
    )
    gw_svc.activate_giveaway(gw.id)

    # Find winning ticket and trigger via callback
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    bot.handle_update({
        "callback_query": {
            "id": "cb_win_test",
            "data": f"giveaway:pick:{gw.id}:{winning_ticket.number}",
            "message": {"message_id": 100, "chat": {"id": customer_user.telegram_user_id}},
            "from": {
                "id": customer_user.telegram_user_id,
                "first_name": "Joe",
                "username": "hostile_user",
            },
        }
    })

    # Find the WIN message sent to customer
    customer_msgs = [
        m for m in (client.sent_messages + client.edited_messages)
        if m["chat_id"] == customer_user.telegram_user_id
        and "CONGRATULATIONS" in m.get("text", "")
    ]
    assert customer_msgs, "Expected a WIN congratulations message"
    text = customer_msgs[-1]["text"]

    # Raw hostile product name must NOT appear
    assert HOSTILE_PRODUCT_NAME not in text, f"Raw product.name leaked in WIN: {text!r}"

    # Escaped form must appear
    assert html.escape(HOSTILE_PRODUCT_NAME) in text, f"Escaped product name missing: {text!r}"

    # <b> tags must be balanced
    assert text.count("<b>") == text.count("</b>")

    # Customer must NOT see winning ticket structure info (only their own ticket number)
    assert "🏆 Winning" not in text  # admin-only label


# ===========================================================================
# Regression: admin ticket overview — names already escaped (baseline check)
# ===========================================================================

def test_admin_ticket_overview_escapes_gw_name_and_winner_name(html_setup):
    """Baseline: _render_admin_gw_tickets must escape gw.name and winner first_name."""
    bot = html_setup["bot"]
    client = html_setup["client"]
    db = html_setup["db"]
    product = html_setup["product"]
    settings = html_setup["settings"]
    customer_user = html_setup["customer_user"]

    from app.services.giveaway_service import AttemptResultType

    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name=HOSTILE_GW_NAME,
        product_id=product.id,
        ticket_count=10,
        winner_count=3,
    )
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)
    result = gw_svc.process_ticket_attempt(gw.id, customer_user.id, winning_ticket.number)
    assert result.type == AttemptResultType.WIN

    db.expire_all()

    bot._render_admin_gw_tickets(99901, db, gw.id)
    text = client.sent_messages[-1]["text"]

    # Raw hostile giveaway name must not appear
    assert HOSTILE_GW_NAME not in text
    # Escaped form must appear
    assert html.escape(HOSTILE_GW_NAME) in text

    # Raw hostile user name must not appear in the ticket claim line
    assert HOSTILE_USER_FIRST_NAME not in text
    assert html.escape(HOSTILE_USER_FIRST_NAME) in text

    # Admin CAN see the claimed winning ticket (intentional)
    assert "🏆 WIN" in text
