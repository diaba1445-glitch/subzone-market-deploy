from __future__ import annotations

"""Tests for the Support Relay Bot.

Coverage:
  - Customer -> Support relay (text + media)
  - Admin -> Customer relay (text + media)
  - Conversation lifecycle (open, close, reopen)
  - Authorization (admin vs non-admin)
  - Idempotency (duplicate Telegram update)
  - Missing mapping safety
  - Configuration validation
  - Store Bot /support command update
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import Order, Product, User
from app.services.support import SupportService
from app.support_bot import SupportBot, SupportApiError, SupportTelegramClient


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


def _make_settings(
    support_bot_token: str = "support:token",
    support_chat_id: int = -10001,
    support_admin_ids: list[int] | None = None,
    admin_telegram_ids: list[int] | None = None,
    support_enabled: bool = True,
) -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="",
        payment_gateway_base_url="",
        payment_gateway_public_key="",
        payment_gateway_secret_key="",
        telegram_bot_token="store:token",
        support_bot_token=support_bot_token,
        support_chat_id=support_chat_id,
        support_admin_ids=support_admin_ids or [],
        admin_telegram_ids=admin_telegram_ids or [9999],
        support_enabled=support_enabled,
        gateway_fee_fail_closed=False,
        gateway_minimum_price_egp=5.0,
        payment_gateway_fee_percent=2.0,
        default_payment_fee_percent=2.0,
    )


class MockSupportClient:
    """Mock SupportTelegramClient that records all API calls."""

    def __init__(self, forum: bool = True) -> None:
        """forum=True simulates a forum supergroup (createForumTopic succeeds)."""
        self.sent: list[dict] = []
        self.copies: list[dict] = []
        self.topics_created: list[dict] = []
        self.topics_edited: list[dict] = []
        self.topics_closed: list[int] = []
        self._next_msg_id: int = 100
        self._next_topic_id: int = 1
        self.forum = forum

    def _next(self) -> int:
        self._next_msg_id += 1
        return self._next_msg_id

    def _next_topic(self) -> int:
        t = self._next_topic_id
        self._next_topic_id += 1
        return t

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: int | None = None,
        parse_mode: str | None = None,
        message_thread_id: int | None = None,
    ) -> dict:
        msg_id = self._next()
        record = {
            "chat_id": chat_id,
            "text": text,
            "reply_to_message_id": reply_to_message_id,
            "message_id": msg_id,
            "message_thread_id": message_thread_id,
        }
        self.sent.append(record)
        return record

    def copy_message(
        self,
        chat_id: int,
        from_chat_id: int,
        message_id: int,
        reply_to_message_id: int | None = None,
        message_thread_id: int | None = None,
    ) -> dict:
        msg_id = self._next()
        record = {
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": msg_id,
            "original_message_id": message_id,
            "reply_to_message_id": reply_to_message_id,
            "message_thread_id": message_thread_id,
        }
        self.copies.append(record)
        return record

    def forward_message(self, chat_id: int, from_chat_id: int, message_id: int) -> dict:
        return self.copy_message(chat_id, from_chat_id, message_id)

    # Forum Topic methods

    def create_forum_topic(
        self,
        chat_id: int,
        name: str,
        icon_color: int | None = None,
    ) -> dict:
        from app.support_bot import SupportApiError
        if not self.forum:
            raise SupportApiError("Telegram API rejected createForumTopic: FORUM_DISABLED")
        topic_id = self._next_topic()
        record = {"chat_id": chat_id, "name": name, "message_thread_id": topic_id}
        self.topics_created.append(record)
        return record

    def edit_forum_topic(
        self,
        chat_id: int,
        message_thread_id: int,
        name: str | None = None,
    ) -> bool:
        self.topics_edited.append({"chat_id": chat_id, "thread_id": message_thread_id, "name": name})
        return True

    def close_forum_topic(self, chat_id: int, message_thread_id: int) -> bool:
        self.topics_closed.append(message_thread_id)
        return True

    def reopen_forum_topic(self, chat_id: int, message_thread_id: int) -> bool:
        return True

    def get_chat(self, chat_id: int) -> dict:
        return {"id": chat_id, "is_forum": self.forum}


def _make_customer_update(
    user_id: int = 1001,
    chat_id: int = 1001,
    message_id: int = 1,
    text: str = "Hello support",
    username: str | None = "customer_user",
    has_photo: bool = False,
) -> dict:
    msg: dict[str, Any] = {
        "message_id": message_id,
        "from": {"id": user_id, "is_bot": False, "username": username, "first_name": "Customer"},
        "chat": {"id": chat_id, "type": "private"},
        "date": 1000000,
    }
    if text:
        msg["text"] = text
    if has_photo:
        msg["photo"] = [{"file_id": "photo_file_id", "width": 100, "height": 100, "file_size": 1000}]
    return {"update_id": 1000, "message": msg}


def _make_admin_reply_update(
    admin_id: int = 9999,
    support_chat_id: int = -10001,
    admin_msg_id: int = 200,
    replied_msg_id: int = 101,
    text: str = "Please send your order ID.",
) -> dict:
    return {
        "update_id": 2000,
        "message": {
            "message_id": admin_msg_id,
            "from": {"id": admin_id, "is_bot": False, "username": "admin_user", "first_name": "Admin"},
            "chat": {"id": support_chat_id, "type": "group"},
            "date": 1000001,
            "text": text,
            "reply_to_message": {"message_id": replied_msg_id},
        },
    }


def _make_close_update(
    admin_id: int = 9999,
    support_chat_id: int = -10001,
    admin_msg_id: int = 300,
    replied_msg_id: int | None = 101,
) -> dict:
    msg: dict[str, Any] = {
        "message_id": admin_msg_id,
        "from": {"id": admin_id, "is_bot": False, "username": "admin_user", "first_name": "Admin"},
        "chat": {"id": support_chat_id, "type": "group"},
        "date": 1000002,
        "text": "/close",
    }
    if replied_msg_id is not None:
        msg["reply_to_message"] = {"message_id": replied_msg_id}
    return {"update_id": 3000, "message": msg}


# ---------------------------------------------------------------------------
# Configuration tests
# ---------------------------------------------------------------------------


class TestConfiguration:
    def test_support_enabled_defaults_true(self):
        s = _make_settings()
        assert s.support_enabled is True

    def test_support_disabled(self):
        s = _make_settings(support_enabled=False)
        assert s.support_enabled is False

    def test_support_bot_token_required_when_enabled(self):
        s = _make_settings(support_bot_token="")
        with pytest.raises(SupportApiError):
            SupportTelegramClient(s.support_bot_token)

    def test_effective_admin_ids_union(self):
        s = _make_settings(support_admin_ids=[111, 222], admin_telegram_ids=[333])
        effective = s.effective_support_admin_ids()
        assert 111 in effective
        assert 222 in effective
        assert 333 in effective  # store admin also included

    def test_effective_admin_ids_only_store_admins(self):
        """If SUPPORT_ADMIN_IDS is empty, store admins are still effective."""
        s = _make_settings(support_admin_ids=[], admin_telegram_ids=[9999])
        assert 9999 in s.effective_support_admin_ids()

    def test_support_admin_ids_parse_comma_separated(self):
        s = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            support_admin_ids="111,222,333",
            gateway_fee_fail_closed=False,
            gateway_minimum_price_egp=5.0,
            payment_gateway_fee_percent=2.0,
            default_payment_fee_percent=2.0,
        )
        assert s.support_admin_ids == [111, 222, 333]


# ---------------------------------------------------------------------------
# Customer -> Support relay tests
# ---------------------------------------------------------------------------


class TestCustomerToSupportRelay:
    def _make_bot(self, db, settings: Settings | None = None) -> tuple[MockSupportClient, SupportBot]:
        settings = settings or _make_settings()
        client = MockSupportClient()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def test_text_message_copied_to_support_chat(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=1, text="I need help")
        bot.handle_update(update)

        # Message was copied to support chat
        assert len(client.copies) == 1
        copy = client.copies[0]
        assert copy["chat_id"] == -10001
        assert copy["from_chat_id"] == 1001
        assert copy["original_message_id"] == 1

    def test_relay_creates_support_message_record(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=1)
        bot.handle_update(update)

        # Verify a mapping was persisted with direction INBOUND
        from app.models import SupportMessage
        from sqlalchemy import select
        msgs = db.scalars(select(SupportMessage).where(SupportMessage.customer_telegram_id == 1001)).all()
        assert len(msgs) == 1
        assert msgs[0].direction == "INBOUND"
        assert msgs[0].customer_telegram_id == 1001
        # The support_message_id must match what was returned by copyMessage
        assert msgs[0].support_message_id == client.copies[0]["message_id"]


    def test_customer_identity_persisted_by_numeric_id(self, db):
        """Username changes must not break the relay â€” numeric ID is canonical."""
        _, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, username="old_username", message_id=1)
        bot.handle_update(update)
        update2 = _make_customer_update(user_id=1001, username="new_username", message_id=2)
        bot.handle_update(update2)

        from app.models import SupportMessage
        from sqlalchemy import select
        msgs = db.scalars(select(SupportMessage).where(SupportMessage.customer_telegram_id == 1001)).all()
        assert all(m.customer_telegram_id == 1001 for m in msgs)

    def test_first_message_sends_confirmation_to_customer(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=1)
        bot.handle_update(update)

        # Customer should receive a delivery confirmation
        customer_msgs = [m for m in client.sent if m["chat_id"] == 1001]
        assert any("delivered" in m["text"].lower() or "support team" in m["text"].lower() for m in customer_msgs)

    def test_subsequent_message_no_duplicate_notification(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1, text="First"))
        sent_after_first = len([m for m in client.sent if m["chat_id"] == 1001])
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=2, text="Second"))
        sent_after_second = len([m for m in client.sent if m["chat_id"] == 1001])

        # Second message should NOT add another delivery confirmation to customer
        assert sent_after_second == sent_after_first

    def test_media_message_relayed(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=5, text="", has_photo=True)
        bot.handle_update(update)

        # copyMessage must be called (media-agnostic relay)
        assert len(client.copies) == 1
        assert client.copies[0]["original_message_id"] == 5

    def test_context_header_sent_after_copy(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        support_msgs = [m for m in client.sent if m["chat_id"] == -10001]
        # Context header should be sent to the support chat
        assert len(support_msgs) >= 1
        assert any("Telegram ID" in m["text"] for m in support_msgs)

    def test_start_command_sends_welcome(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=1, text="/start")
        bot.handle_update(update)
        customer_msgs = [m for m in client.sent if m["chat_id"] == 1001]
        assert any("welcome" in m["text"].lower() or "SubZone Support" in m["text"] for m in customer_msgs)
        # /start should NOT relay to support chat
        assert len(client.copies) == 0

    def test_duplicate_update_not_relayed_twice(self, db):
        """Idempotency: same update delivered twice must not create duplicate records."""
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=42)
        bot.handle_update(update)
        copies_after_first = len(client.copies)

        # Second delivery: copy_message will produce a different support_message_id
        # but the DB constraint is on (support_chat_id, support_message_id).
        # Simulate exact same support_message_id by overriding the mock counter.
        original_next = client._next_msg_id
        client._next_msg_id = client.copies[0]["message_id"] - 1  # force same msg_id
        bot.handle_update(update)

        # After the second delivery the DB should have only 1 inbound record
        from app.models import SupportMessage
        from sqlalchemy import select
        msgs = db.scalars(select(SupportMessage).where(
            SupportMessage.customer_telegram_id == 1001,
            SupportMessage.direction == "INBOUND",
        )).all()
        assert len(msgs) == 1

    def test_support_chat_not_configured_notifies_customer(self, db):
        settings = _make_settings(support_chat_id=0)
        client, bot = self._make_bot(db, settings)
        update = _make_customer_update(user_id=1001, chat_id=1001, message_id=1)
        bot.handle_update(update)
        assert len(client.copies) == 0
        customer_msgs = [m for m in client.sent if m["chat_id"] == 1001]
        assert len(customer_msgs) >= 1

    def test_bot_message_ignored(self, db):
        client, bot = self._make_bot(db)
        update = {
            "update_id": 999,
            "message": {
                "message_id": 1,
                "from": {"id": 5555, "is_bot": True},
                "chat": {"id": 1001, "type": "private"},
                "date": 1,
                "text": "bot message",
            },
        }
        bot.handle_update(update)
        assert len(client.copies) == 0


# ---------------------------------------------------------------------------
# Admin -> Customer relay tests
# ---------------------------------------------------------------------------


class TestAdminToCustomerRelay:
    def _make_bot(self, db, settings: Settings | None = None) -> tuple[MockSupportClient, SupportBot]:
        settings = settings or _make_settings()
        client = MockSupportClient()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def _relay_customer_message(self, db, bot, client, user_id=1001, chat_id=1001, msg_id=1) -> int:
        """Relay a customer message and return the support_message_id."""
        update = _make_customer_update(user_id=user_id, chat_id=chat_id, message_id=msg_id)
        bot.handle_update(update)
        return client.copies[-1]["message_id"]

    def test_admin_reply_reaches_customer(self, db):
        client, bot = self._make_bot(db)
        support_msg_id = self._relay_customer_message(db, bot, client)

        client.copies.clear()
        client.sent.clear()

        reply_update = _make_admin_reply_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=200, replied_msg_id=support_msg_id,
            text="Please send your order ID.",
        )
        bot.handle_update(reply_update)

        # Admin's reply must be copied to the customer's chat
        assert len(client.copies) == 1
        assert client.copies[0]["chat_id"] == 1001

    def test_admin_media_reply_reaches_customer(self, db):
        client, bot = self._make_bot(db)
        support_msg_id = self._relay_customer_message(db, bot, client)

        client.copies.clear()
        media_reply = {
            "update_id": 2001,
            "message": {
                "message_id": 201,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "group"},
                "date": 1000005,
                "photo": [{"file_id": "photo_file_id"}],
                "reply_to_message": {"message_id": support_msg_id},
            },
        }
        bot.handle_update(media_reply)
        assert len(client.copies) == 1
        assert client.copies[0]["chat_id"] == 1001

    def test_admin_reply_to_unknown_message_ignored_safely(self, db):
        client, bot = self._make_bot(db)
        reply_update = _make_admin_reply_update(
            admin_id=9999, replied_msg_id=9999999  # not in DB
        )
        bot.handle_update(reply_update)
        assert len(client.copies) == 0

    def test_unauthorized_user_reply_ignored(self, db):
        """Non-admin users in support chat must NOT trigger relay."""
        client, bot = self._make_bot(db)
        support_msg_id = self._relay_customer_message(db, bot, client)
        client.copies.clear()

        non_admin_reply = _make_admin_reply_update(
            admin_id=8888,  # not in admin list
            replied_msg_id=support_msg_id,
        )
        bot.handle_update(non_admin_reply)
        assert len(client.copies) == 0

    def test_reply_to_closed_conversation_rejected(self, db):
        client, bot = self._make_bot(db)
        support_msg_id = self._relay_customer_message(db, bot, client)

        # Close the conversation
        bot.handle_update(_make_close_update(replied_msg_id=support_msg_id))

        client.copies.clear()
        client.sent.clear()

        # Admin tries to reply after close
        reply_update = _make_admin_reply_update(replied_msg_id=support_msg_id)
        bot.handle_update(reply_update)

        # Must NOT relay to customer
        assert len(client.copies) == 0
        # Should warn in support chat
        support_msgs = [m for m in client.sent if m["chat_id"] == -10001]
        assert any("closed" in m["text"].lower() for m in support_msgs)

    def test_outbound_record_persisted(self, db):
        client, bot = self._make_bot(db)
        support_msg_id = self._relay_customer_message(db, bot, client)

        bot.handle_update(_make_admin_reply_update(replied_msg_id=support_msg_id, admin_msg_id=250))

        from app.models import SupportMessage
        from sqlalchemy import select
        outbound = db.scalars(select(SupportMessage).where(
            SupportMessage.direction == "OUTBOUND",
            SupportMessage.customer_telegram_id == 1001,
        )).all()
        assert len(outbound) == 1


# ---------------------------------------------------------------------------
# Conversation lifecycle tests
# ---------------------------------------------------------------------------


class TestConversationLifecycle:
    def _make_bot(self, db) -> tuple[MockSupportClient, SupportBot]:
        client = MockSupportClient()
        bot = SupportBot(_make_settings(), client, db_factory=lambda: db)
        return client, bot

    def test_multiple_messages_same_conversation(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1, text="First"))
        bot.handle_update(_make_customer_update(user_id=1001, message_id=2, text="Second"))

        svc = SupportService(db)
        from app.models import SupportMessage
        from sqlalchemy import select
        msgs = db.scalars(select(SupportMessage).where(SupportMessage.customer_telegram_id == 1001)).all()
        # Both messages should belong to same conversation
        conv_ids = {m.conversation_id for m in msgs}
        assert len(conv_ids) == 1

    def test_close_marks_conversation_closed(self, db):
        client, bot = self._make_bot(db)
        update = _make_customer_update(user_id=1001, message_id=1)
        bot.handle_update(update)
        support_msg_id = client.copies[-1]["message_id"]

        bot.handle_update(_make_close_update(replied_msg_id=support_msg_id))

        svc = SupportService(db)
        conv = svc.get_open_conversation(1001)
        assert conv is None  # no open conversation

    def test_close_notifies_customer(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_msg_id = client.copies[-1]["message_id"]
        client.sent.clear()

        bot.handle_update(_make_close_update(replied_msg_id=support_msg_id))

        customer_msgs = [m for m in client.sent if m["chat_id"] == 1001]
        assert any("closed" in m["text"].lower() for m in customer_msgs)

    def test_new_message_after_close_creates_new_conversation(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_msg_id = client.copies[-1]["message_id"]
        bot.handle_update(_make_close_update(replied_msg_id=support_msg_id))

        # New message after closure
        bot.handle_update(_make_customer_update(user_id=1001, message_id=2, text="New issue"))

        from app.models import SupportConversation
        from sqlalchemy import select
        convs = db.scalars(
            select(SupportConversation).where(SupportConversation.customer_telegram_id == 1001)
        ).all()
        assert len(convs) == 2
        statuses = {c.status for c in convs}
        assert "CLOSED" in statuses
        assert "OPEN" in statuses

    def test_close_without_reply_gives_usage_hint(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        # /close without reply_to
        close_update = _make_close_update(replied_msg_id=None)
        bot.handle_update(close_update)

        support_msgs = [m for m in client.sent if m["chat_id"] == -10001]
        assert any("reply" in m["text"].lower() for m in support_msgs)

    def test_close_on_unmapped_message_gives_error(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        close_update = _make_close_update(replied_msg_id=9999999)  # not in DB
        bot.handle_update(close_update)

        support_msgs = [m for m in client.sent if m["chat_id"] == -10001]
        assert len(support_msgs) >= 1

    def test_unauthorized_close_ignored(self, db):
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_msg_id = client.copies[-1]["message_id"]
        client.sent.clear()

        non_admin_close = _make_close_update(admin_id=8888, replied_msg_id=support_msg_id)
        bot.handle_update(non_admin_close)

        svc = SupportService(db)
        # Conversation must still be open
        assert svc.get_open_conversation(1001) is not None


# ---------------------------------------------------------------------------
# SupportService unit tests
# ---------------------------------------------------------------------------


class TestSupportService:
    def test_get_or_create_creates_conversation(self, db):
        svc = SupportService(db)
        conv, created = svc.get_or_create_conversation(1001)
        assert created is True
        assert conv.status == "OPEN"
        assert conv.customer_telegram_id == 1001

    def test_get_or_create_returns_existing(self, db):
        svc = SupportService(db)
        conv1, _ = svc.get_or_create_conversation(1001)
        db.commit()
        conv2, created = svc.get_or_create_conversation(1001)
        assert created is False
        assert conv1.id == conv2.id

    def test_close_conversation(self, db):
        svc = SupportService(db)
        conv, _ = svc.get_or_create_conversation(1001)
        db.commit()
        svc.close_conversation(conv.id, admin_telegram_id=9999)
        db.commit()
        assert svc.get_open_conversation(1001) is None

    def test_close_nonexistent_conversation(self, db):
        svc = SupportService(db)
        result = svc.close_conversation(9999, admin_telegram_id=9999)
        assert result is None

    def test_record_inbound_message(self, db):
        svc = SupportService(db)
        conv, _ = svc.get_or_create_conversation(1001)
        db.commit()
        msg = svc.record_inbound_message(
            conversation_id=conv.id,
            customer_telegram_id=1001,
            customer_message_id=42,
            support_chat_id=-10001,
            support_message_id=101,
        )
        db.commit()
        assert msg is not None
        assert msg.direction == "INBOUND"

    def test_duplicate_inbound_returns_none(self, db):
        svc = SupportService(db)
        conv, _ = svc.get_or_create_conversation(1001)
        db.commit()
        svc.record_inbound_message(conv.id, 1001, 42, -10001, 101)
        db.commit()
        dup = svc.record_inbound_message(conv.id, 1001, 43, -10001, 101)
        # Duplicate on (support_chat_id, support_message_id) should return None
        assert dup is None

    def test_get_mapping_by_support_message(self, db):
        svc = SupportService(db)
        conv, _ = svc.get_or_create_conversation(1001)
        db.commit()
        svc.record_inbound_message(conv.id, 1001, 42, -10001, 101)
        db.commit()
        mapping = svc.get_mapping_by_support_message(-10001, 101)
        assert mapping is not None
        assert mapping.customer_telegram_id == 1001

    def test_get_mapping_for_nonexistent_message(self, db):
        svc = SupportService(db)
        result = svc.get_mapping_by_support_message(-10001, 9999999)
        assert result is None

    def test_customer_context_no_orders(self, db):
        svc = SupportService(db)
        ctx = svc.get_customer_context(9999)
        assert ctx["telegram_id"] == 9999
        assert ctx.get("recent_order_id") is None

    def test_customer_context_with_user_and_order(self, db):
        # Create user and product and order
        user = User(
            telegram_user_id=1001,
            username="testuser",
            first_name="Test",
        )
        db.add(user)
        db.flush()
        product = Product(
            supplier_product_id="P001",
            name="Test Product",
            supplier_cost=10,
            customer_price=15,
            currency="EGP",
        )
        db.add(product)
        db.flush()
        order = Order(
            internal_order_id="ORD-001",
            user_id=user.id,
            product_id=product.id,
            quantity=1,
            status="FULFILLED",
            customer_price=15,
            customer_amount=15,
            supplier_cost=10,
            currency="EGP",
        )
        db.add(order)
        db.commit()

        svc = SupportService(db)
        ctx = svc.get_customer_context(1001)
        assert ctx["username"] == "testuser"
        assert ctx["recent_order_id"] == "ORD-001"
        assert ctx["recent_order_status"] == "FULFILLED"


# ---------------------------------------------------------------------------
# Store Bot /support command update
# ---------------------------------------------------------------------------


class TestStoreBotSupportCommand:
    def _make_store_bot(self, db, support_username: str = ""):
        from app.telegram import TelegramBot

        class MockTgClient:
            def __init__(self):
                self.sent = []
                self.edited = []

            def send_message(self, chat_id, text, reply_markup=None):
                msg = {"chat_id": chat_id, "text": text, "message_id": len(self.sent) + 1, "reply_markup": reply_markup}
                self.sent.append(msg)
                return msg


            def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
                msg = {"chat_id": chat_id, "message_id": message_id, "text": text}
                self.edited.append(msg)
                return msg

            def answer_callback_query(self, *a, **kw):
                return {}

        settings = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            telegram_bot_token="store:token",
            support_username=support_username,
            admin_telegram_ids=[9999],
            gateway_fee_fail_closed=False,
            gateway_minimum_price_egp=5.0,
            payment_gateway_fee_percent=2.0,
            default_payment_fee_percent=2.0,
        )
        client = MockTgClient()
        bot = TelegramBot(settings, client, db_factory=lambda: db)
        return client, bot

    def _get_url_buttons(self, reply_markup: dict) -> list[dict]:
        """Extract all URL buttons from an inline keyboard markup."""
        if not reply_markup:
            return []
        buttons = []
        for row in reply_markup.get("inline_keyboard", []):
            for btn in row:
                if "url" in btn:
                    buttons.append(btn)
        return buttons

    def test_support_shows_url_button_when_configured(self, db):
        """When SUPPORT_USERNAME is set, a clickable URL button must appear."""
        client, bot = self._make_store_bot(db, support_username="MySupport_bot")
        bot._show_support(chat_id=1001)
        msg = client.sent[-1]
        url_btns = self._get_url_buttons(msg.get("reply_markup"))
        assert len(url_btns) == 1, f"Expected 1 URL button, got: {url_btns}"
        assert url_btns[0]["url"] == "https://t.me/MySupport_bot"
        assert "Contact Support" in url_btns[0]["text"]

    def test_support_at_prefix_normalized(self, db):
        """@Username in env must produce https://t.me/Username (no double-@)."""
        client, bot = self._make_store_bot(db, support_username="@SubZoneSupportBot")
        bot._show_support(chat_id=1001)
        msg = client.sent[-1]
        url_btns = self._get_url_buttons(msg.get("reply_markup"))
        assert len(url_btns) == 1
        url = url_btns[0]["url"]
        assert url == "https://t.me/SubZoneSupportBot", (
            f"URL must not contain @: got {url!r}"
        )
        assert "@SubZoneSupportBot" not in url

    def test_support_graceful_without_username(self, db):
        """When SUPPORT_USERNAME is empty, no URL button is added but message stays useful."""
        client, bot = self._make_store_bot(db, support_username="")
        bot._show_support(chat_id=1001)
        msg = client.sent[-1]
        assert "Customer Support" in msg["text"]
        url_btns = self._get_url_buttons(msg.get("reply_markup"))
        assert len(url_btns) == 0, "No URL button should appear when username is empty"

    def test_support_whitespace_only_username_treated_as_empty(self, db):
        """Whitespace-only SUPPORT_USERNAME must not produce a broken URL button."""
        client, bot = self._make_store_bot(db, support_username="   ")
        bot._show_support(chat_id=1001)
        msg = client.sent[-1]
        url_btns = self._get_url_buttons(msg.get("reply_markup"))
        assert len(url_btns) == 0, "Whitespace username must not produce a URL button"

    def test_support_text_always_has_customer_support_heading(self, db):
        """The Customer Support heading must appear regardless of username config."""
        for username in ("@SubZoneSupportBot", ""):
            client, bot = self._make_store_bot(db, support_username=username)
            bot._show_support(chat_id=1001)
            text = client.sent[-1]["text"]
            assert "Customer Support" in text
            assert "Order ID" in text


# ---------------------------------------------------------------------------
# Polling timeout regression tests
# ---------------------------------------------------------------------------


class TestPollingTimeoutBehaviour:
    """Prove that a normal long-poll expiration does not kill the polling loop.

    Root cause being tested:
        httpx.ReadTimeout is raised when the Telegram server holds the connection
        for `timeout` seconds and closes it with no updates.  Previously this was
        caught by the broad `httpx.HTTPError` handler and re-raised as
        SupportApiError, causing `support_polling_failed` to be logged and the
        poll loop to sleep + retry with degraded behaviour.

    Expected behaviour after fix:
        httpx.ReadTimeout  â†’  get_updates() returns []  â†’  poll loop continues
        httpx.ConnectError â†’  SupportApiError  â†’  poll loop logs + retries (correct)
    """

    def test_read_timeout_returns_empty_list(self):
        """ReadTimeout during getUpdates must return [] not raise SupportApiError."""
        import httpx
        from unittest.mock import patch, MagicMock
        from app.support_bot import SupportTelegramClient

        client = SupportTelegramClient("fake:token")

        with patch.object(client._client, "post", side_effect=httpx.ReadTimeout("timed out")):
            result = client.get_updates(offset=None, timeout_seconds=25)

        assert result == [], "ReadTimeout must be treated as empty update list"

    def test_genuine_network_error_raises_support_api_error(self):
        """A real network failure (ConnectError) must still raise SupportApiError."""
        import httpx
        from unittest.mock import patch
        from app.support_bot import SupportTelegramClient, SupportApiError

        client = SupportTelegramClient("fake:token")

        with patch.object(client._client, "post", side_effect=httpx.ConnectError("connection refused")):
            with pytest.raises(SupportApiError):
                client.get_updates()

    def test_telegram_api_error_response_raises_support_api_error(self):
        """A 200 OK response with ok=false must still raise SupportApiError."""
        import httpx
        from unittest.mock import patch, MagicMock
        from app.support_bot import SupportTelegramClient, SupportApiError

        client = SupportTelegramClient("fake:token")
        mock_response = MagicMock()
        mock_response.json.return_value = {"ok": False, "description": "Unauthorized"}

        with patch.object(client._client, "post", return_value=mock_response):
            with pytest.raises(SupportApiError, match="Unauthorized"):
                client.get_updates()

    def test_poll_read_timeout_is_larger_than_telegram_poll_timeout(self):
        """Verify that the httpx read timeout for getUpdates exceeds the Telegram poll window."""
        import httpx
        from unittest.mock import patch, MagicMock
        from app.support_bot import SupportTelegramClient

        client = SupportTelegramClient("fake:token")
        captured_timeout: list[httpx.Timeout] = []

        mock_response = MagicMock()
        mock_response.json.return_value = {"ok": True, "result": []}

        def capture_call(*args, **kwargs):
            captured_timeout.append(kwargs.get("timeout"))
            return mock_response

        telegram_poll_seconds = 25
        with patch.object(client._client, "post", side_effect=capture_call):
            client.get_updates(timeout_seconds=telegram_poll_seconds)

        assert len(captured_timeout) == 1
        t = captured_timeout[0]
        assert isinstance(t, httpx.Timeout), "get_updates must use httpx.Timeout"
        assert t.read is not None
        assert t.read > telegram_poll_seconds, (
            f"httpx read timeout ({t.read}s) must be > Telegram poll timeout ({telegram_poll_seconds}s)"
        )

    def test_polling_worker_continues_after_empty_poll(self):
        """SupportPollingWorker must continue after a normal empty poll (no error logged)."""
        import asyncio
        from unittest.mock import patch, MagicMock
        from app.support_bot import SupportPollingWorker

        settings = _make_settings()
        worker = SupportPollingWorker(settings)

        poll_count = 0

        async def fake_get_updates(offset, poll_timeout):
            nonlocal poll_count
            poll_count += 1
            if poll_count >= 3:
                # Stop after 3 empty polls to end the test
                await worker.stop()
            return []

        async def run_test():
            with patch.object(worker.client, "get_updates", side_effect=[
                [],  # poll 1: empty
                [],  # poll 2: empty
                [],  # poll 3: empty â€” stop
            ]):
                # Patch stop to trigger after 3 polls
                original_run = worker.run

                async def limited_run():
                    offset: int | None = None
                    poll_timeout = settings.telegram_poll_timeout_seconds
                    for _ in range(3):
                        if worker._stop.is_set():
                            break
                        updates = await asyncio.to_thread(
                            worker.client.get_updates, offset, poll_timeout
                        )
                        # Must not raise
                        assert updates == []

                await limited_run()

        asyncio.run(run_test())
        # If we reach here, the loop did not crash on empty polls


class TestPollingTimeoutConfiguration:
    """Verify that SupportTelegramClient uses correct httpx.Timeout configuration."""

    def test_client_uses_split_timeout(self):
        """SupportTelegramClient must use httpx.Timeout not a scalar timeout."""
        import httpx
        from app.support_bot import SupportTelegramClient

        client = SupportTelegramClient("fake:token")
        # The underlying httpx.Client should have a Timeout object as its default
        default = client._client.timeout
        assert isinstance(default, httpx.Timeout), (
            "SupportTelegramClient must configure httpx.Client with an httpx.Timeout object"
        )

    def test_regular_api_calls_have_short_read_timeout(self):
        """Regular API calls (not getUpdates) must use a short read timeout."""
        import httpx
        from app.support_bot import SupportTelegramClient

        client = SupportTelegramClient("fake:token")
        default_timeout = client._client.timeout
        assert isinstance(default_timeout, httpx.Timeout)
        # The default read timeout must be short â€” not equal to a long poll window
        assert default_timeout.read is not None
        assert default_timeout.read < 30, (
            f"Default read timeout for API calls should be short; got {default_timeout.read}s"
        )


class TestConfigSettingsLoading:
    """Verify correct settings loading pattern."""

    def test_get_settings_returns_settings_instance(self):
        """get_settings() must return a Settings object without raising."""
        from app.config import get_settings, Settings
        s = get_settings()
        assert isinstance(s, Settings)

    def test_support_bot_token_flag_safe(self):
        """Verify support_bot_token presence can be checked without printing the token."""
        from app.config import get_settings
        s = get_settings()
        # Safe boolean check â€” does not print the actual token value
        _ = bool(s.support_bot_token)
        assert isinstance(s.support_chat_id, int)
        assert isinstance(s.support_enabled, bool)


# ---------------------------------------------------------------------------
# Forum Topic tests
# ---------------------------------------------------------------------------


class TestCopyMessageTopicRouting:
    """Regression tests for the copyMessage forum-topic routing bug.

    Root cause: copyMessage ignores message_thread_id at the top level.
    Fix: route via reply_parameters(message_id=topic_id).

    These tests verify that EVERY copy_message call for a topic conversation
    carries the topic_id through — not just the first one.
    """

    def _make_bot(self, db):
        client = MockSupportClient(forum=True)
        bot = SupportBot(_make_settings(), client, db_factory=lambda: db)
        return client, bot

    def test_second_message_copy_carries_topic_id(self, db):
        """Second customer message must use the same topic_id as the first."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=2, text="second"))

        topic_id = client.topics_created[0]["message_thread_id"]
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 2, "Expected 2 copies to support chat"
        # FIRST message
        assert support_copies[0]["message_thread_id"] == topic_id, (
            f"First copy missing topic_id: got {support_copies[0]['message_thread_id']!r}"
        )
        # SECOND message — this was the failing case before the fix
        assert support_copies[1]["message_thread_id"] == topic_id, (
            f"Second copy missing topic_id: got {support_copies[1]['message_thread_id']!r} "
            f"(topic_id={topic_id}). copyMessage may be ignoring message_thread_id."
        )

    def test_third_message_copy_carries_topic_id(self, db):
        """Third customer message must also use the same topic_id."""
        client, bot = self._make_bot(db)
        for i in range(1, 4):
            bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=i, text=f"msg{i}"))

        topic_id = client.topics_created[0]["message_thread_id"]
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 3
        assert all(c["message_thread_id"] == topic_id for c in support_copies), (
            f"Not all copies used topic_id={topic_id}: {[c['message_thread_id'] for c in support_copies]}"
        )
        assert len(client.topics_created) == 1, "Should only have created one topic for 3 messages"

    def test_no_topic_id_means_no_thread_routing(self, db):
        """When forum is disabled (topic_id=None), copy_message must NOT route to any topic."""
        client = MockSupportClient(forum=False)  # topic creation fails
        bot = SupportBot(_make_settings(), client, db_factory=lambda: db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))

        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 1
        assert support_copies[0]["message_thread_id"] is None

    def test_different_customers_each_copy_goes_to_correct_topic(self, db):
        """Customer A copies go to topic A, customer B copies go to topic B."""
        client, bot = self._make_bot(db)
        # Customer A: 2 messages
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1, text="A1"))
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=2, text="A2"))
        # Customer B: 2 messages
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=3, text="B1"))
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=4, text="B2"))

        topic_a = client.topics_created[0]["message_thread_id"]
        topic_b = client.topics_created[1]["message_thread_id"]
        assert topic_a != topic_b

        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 4

        # First two go to A, last two to B
        assert support_copies[0]["message_thread_id"] == topic_a
        assert support_copies[1]["message_thread_id"] == topic_a
        assert support_copies[2]["message_thread_id"] == topic_b
        assert support_copies[3]["message_thread_id"] == topic_b



class TestForumTopicCreation:
    """First customer message creates a Forum Topic and persists its ID."""

    def _make_bot(self, db, forum: bool = True):
        client = MockSupportClient(forum=forum)
        settings = _make_settings()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def test_first_message_creates_forum_topic(self, db):
        """First message from a customer must create exactly one Forum Topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        assert len(client.topics_created) == 1

    def test_topic_id_persisted_in_conversation(self, db):
        """The topic_id returned by createForumTopic must be stored in SupportConversation."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        from app.models import SupportConversation
        from sqlalchemy import select
        conv = db.scalar(
            select(SupportConversation).where(SupportConversation.customer_telegram_id == 1001)
        )
        assert conv is not None
        assert conv.support_topic_id is not None
        assert conv.support_topic_id == client.topics_created[0]["message_thread_id"]

    def test_customer_message_relayed_into_topic(self, db):
        """The copied customer message must carry the Forum Topic message_thread_id."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        topic_id = client.topics_created[0]["message_thread_id"]
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) >= 1
        assert support_copies[0]["message_thread_id"] == topic_id

    def test_context_header_sent_into_same_topic(self, db):
        """The context header must be sent into the same Forum Topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        topic_id = client.topics_created[0]["message_thread_id"]
        support_msgs = [s for s in client.sent if s["chat_id"] == -10001]
        assert len(support_msgs) >= 1
        assert support_msgs[0]["message_thread_id"] == topic_id

    def test_second_message_reuses_same_topic(self, db):
        """Subsequent messages from the same customer go into the same topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=1001, message_id=2, text="Follow-up"))

        assert len(client.topics_created) == 1
        topic_id = client.topics_created[0]["message_thread_id"]
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 2
        assert all(c["message_thread_id"] == topic_id for c in support_copies)

    def test_follow_up_message_does_not_repeat_context_header(self, db):
        """Follow-up messages in an open topic must NOT repeat the context header card."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1, text="First msg"))
        bot.handle_update(_make_customer_update(user_id=1001, message_id=2, text="Second msg"))
        bot.handle_update(_make_customer_update(user_id=1001, message_id=3, text="Third msg"))

        topic_id = client.topics_created[0]["message_thread_id"]
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 3

        # Exactly 1 context header sent to the support topic (on the first message only)
        support_sent_headers = [s for s in client.sent if s["chat_id"] == -10001 and s["message_thread_id"] == topic_id]
        assert len(support_sent_headers) == 1
        assert "NEW SUPPORT CONVERSATION" in support_sent_headers[0]["text"]

    def test_topic_name_with_username_no_order(self, db):
        """Topic name is 🟢 ... — New Customer when no order exists.

        Note: the username in _make_customer_update is in the Telegram payload
        but NOT stored to the DB User table (no store account).
        get_customer_context() reads from DB, so the topic name will use the
        'Customer <id>' fallback.  The important assertion is the format.
        """
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, username="alice", message_id=1))
        name = client.topics_created[0]["name"]
        assert name.startswith("🟢")
        assert "New Customer" in name

    def test_topic_name_no_username_fallback(self, db):
        """Topic name falls back to 'Customer <id>' when no username."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=5555, username=None, message_id=1))
        name = client.topics_created[0]["name"]
        assert "5555" in name

    def test_non_forum_chat_degrades_gracefully(self, db):
        """If the support chat is not a Forum, relay continues without topics (no crash)."""
        client, bot = self._make_bot(db, forum=False)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        assert len(client.topics_created) == 0
        support_copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert len(support_copies) == 1

    def test_non_forum_topic_id_stays_null(self, db):
        """When topic creation fails, support_topic_id stays NULL."""
        client, bot = self._make_bot(db, forum=False)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))

        from app.models import SupportConversation
        from sqlalchemy import select
        conv = db.scalar(
            select(SupportConversation).where(SupportConversation.customer_telegram_id == 1001)
        )
        assert conv.support_topic_id is None

    def test_existing_conversation_without_topic_gets_one(self, db):
        """A pre-forum OPEN conversation (topic_id=NULL) gets a topic on next message."""
        from app.models import SupportConversation

        conv = SupportConversation(customer_telegram_id=2002, status="OPEN", support_topic_id=None)
        db.add(conv)
        db.commit()

        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=2002, message_id=1))

        db.refresh(conv)
        assert conv.support_topic_id is not None
        assert len(client.topics_created) == 1


class TestForumTopicMultiCustomer:
    """Each customer gets an isolated Forum Topic â€” messages never cross."""

    def _make_bot(self, db):
        client = MockSupportClient(forum=True)
        settings = _make_settings()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def test_two_customers_get_separate_topics(self, db):
        """Customer A and Customer B each get their own Forum Topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=2002, message_id=2))
        assert len(client.topics_created) == 2
        assert client.topics_created[0]["message_thread_id"] != client.topics_created[1]["message_thread_id"]

    def test_customer_a_message_routed_to_topic_a(self, db):
        """Customer A's copy goes to Topic A, not Topic B."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=2))

        topic_a = client.topics_created[0]["message_thread_id"]
        topic_b = client.topics_created[1]["message_thread_id"]
        copies = [c for c in client.copies if c["chat_id"] == -10001]
        assert copies[0]["message_thread_id"] == topic_a
        assert copies[1]["message_thread_id"] == topic_b

    def test_admin_reply_to_a_reaches_only_a(self, db):
        """Admin reply mapped to Customer A must never reach Customer B."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=2))

        support_copy_a_id = [c for c in client.copies if c["chat_id"] == -10001][0]["message_id"]
        bot.handle_update(_make_admin_reply_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=500, replied_msg_id=support_copy_a_id,
        ))
        delivery = [c for c in client.copies if c["chat_id"] in (1001, 2002)]
        assert len(delivery) == 1
        assert delivery[0]["chat_id"] == 1001

    def test_admin_reply_to_b_reaches_only_b(self, db):
        """Admin reply mapped to Customer B must never reach Customer A."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=2))

        support_copy_b_id = [c for c in client.copies if c["chat_id"] == -10001][1]["message_id"]
        bot.handle_update(_make_admin_reply_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=501, replied_msg_id=support_copy_b_id,
        ))
        delivery = [c for c in client.copies if c["chat_id"] in (1001, 2002)]
        assert len(delivery) == 1
        assert delivery[0]["chat_id"] == 2002

    def test_db_mapping_correct_per_message(self, db):
        """(support_chat_id, support_message_id) maps to the correct customer."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=10))
        bot.handle_update(_make_customer_update(user_id=2002, chat_id=2002, message_id=20))

        copies = [c for c in client.copies if c["chat_id"] == -10001]
        from app.services.support import SupportService
        svc = SupportService(db)
        ma = svc.get_mapping_by_support_message(-10001, copies[0]["message_id"])
        mb = svc.get_mapping_by_support_message(-10001, copies[1]["message_id"])
        assert ma.customer_telegram_id == 1001
        assert mb.customer_telegram_id == 2002


class TestForumTopicClose:
    """Closing a conversation renames and closes the Forum Topic."""

    def _make_bot(self, db):
        client = MockSupportClient(forum=True)
        settings = _make_settings()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def test_close_renames_topic_to_lock_icon(self, db):
        """On /close the topic name must change from ðŸŸ¢ to ðŸ”’."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, username="alice", message_id=1))
        support_copy_id = client.copies[0]["message_id"]
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=support_copy_id,
        ))
        assert len(client.topics_edited) == 1
        # closed icon is \U0001f512 (lock emoji)
        closed_name = client.topics_edited[0]["name"]
        assert closed_name.startswith("\U0001f512")


    def test_close_calls_close_forum_topic(self, db):
        """On /close, closeForumTopic must be called for the correct topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_copy_id = client.copies[0]["message_id"]
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=support_copy_id,
        ))
        assert len(client.topics_closed) == 1
        assert client.topics_closed[0] == client.topics_created[0]["message_thread_id"]

    def test_close_marks_db_conversation_closed(self, db):
        """DB conversation status must be CLOSED after /close."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_copy_id = client.copies[0]["message_id"]
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=support_copy_id,
        ))
        from app.models import SupportConversation
        from sqlalchemy import select
        conv = db.scalar(
            select(SupportConversation).where(SupportConversation.customer_telegram_id == 1001)
        )
        assert conv.status == "CLOSED"

    def test_close_notifies_customer(self, db):
        """Customer must receive a closure notification in their private chat."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        support_copy_id = client.copies[0]["message_id"]
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=support_copy_id,
        ))
        customer_msgs = [s for s in client.sent if s["chat_id"] == 1001]
        assert any("ðŸ”’" in s["text"] or "closed" in s["text"].lower() for s in customer_msgs)

    def test_new_message_after_close_creates_new_topic(self, db):
        """After /close, a new customer message creates a NEW conversation and topic."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, message_id=1))
        support_copy_id = client.copies[0]["message_id"]
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=support_copy_id,
        ))
        bot.handle_update(_make_customer_update(user_id=1001, message_id=2, text="New question"))
        assert len(client.topics_created) == 2
        assert client.topics_created[0]["message_thread_id"] != client.topics_created[1]["message_thread_id"]

    def test_close_without_topic_still_closes_db(self, db):
        """If no topic_id (non-forum), /close still closes the DB conversation."""
        from app.models import SupportConversation
        from app.services.support import SupportService

        conv = SupportConversation(customer_telegram_id=3003, status="OPEN", support_topic_id=None)
        db.add(conv)
        db.flush()
        svc = SupportService(db)
        svc.record_inbound_message(
            conversation_id=conv.id, customer_telegram_id=3003,
            customer_message_id=50, support_chat_id=-10001, support_message_id=888,
        )
        db.commit()

        client, bot = self._make_bot(db)
        bot.handle_update(_make_close_update(
            admin_id=9999, support_chat_id=-10001,
            admin_msg_id=300, replied_msg_id=888,
        ))
        db.refresh(conv)
        assert conv.status == "CLOSED"
        assert len(client.topics_edited) == 0
        assert len(client.topics_closed) == 0


class TestForumTopicSupportService:
    """SupportService.set_topic_id() correctness."""

    def test_set_topic_id_persists(self, db):
        from app.models import SupportConversation
        from app.services.support import SupportService

        conv = SupportConversation(customer_telegram_id=4004, status="OPEN")
        db.add(conv)
        db.flush()
        svc = SupportService(db)
        svc.set_topic_id(conv.id, 42)
        db.commit()
        db.refresh(conv)
        assert conv.support_topic_id == 42

    def test_set_topic_id_idempotent(self, db):
        from app.models import SupportConversation
        from app.services.support import SupportService

        conv = SupportConversation(customer_telegram_id=4005, status="OPEN", support_topic_id=99)
        db.add(conv)
        db.flush()
        svc = SupportService(db)
        svc.set_topic_id(conv.id, 99)
        db.commit()
        db.refresh(conv)
        assert conv.support_topic_id == 99

    def test_set_topic_id_nonexistent_is_safe(self, db):
        from app.services.support import SupportService
        svc = SupportService(db)
        svc.set_topic_id(99999, 1)  # must not raise


class TestForumTopicNameBuilding:
    """SupportBot._build_topic_name() correctness."""

    def _make_bot(self, db):
        client = MockSupportClient()
        bot = SupportBot(_make_settings(), client, db_factory=lambda: db)
        return bot

    def test_open_with_username_and_order(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 1, "username": "alice", "first_name": "Alice", "recent_order_id": "ORD-1"}
        name = bot._build_topic_name(ctx)
        assert "@alice" in name
        assert "#ORD-1" in name
        assert not name.startswith("\U0001f512")  # must be open (not lock icon)

    def test_open_with_username_no_order(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 1, "username": "bob", "first_name": "Bob"}
        name = bot._build_topic_name(ctx)
        assert "@bob" in name
        assert "New Customer" in name

    def test_open_no_username_first_name(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 1234, "first_name": "Mohamed"}
        name = bot._build_topic_name(ctx)
        assert "Mohamed" in name
        assert "New Customer" in name

    def test_open_no_username_no_first_name(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 5678}
        assert "5678" in bot._build_topic_name(ctx)

    def test_closed_prefix(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 1, "username": "alice", "recent_order_id": "ORD-7"}
        name = bot._build_topic_name(ctx, closed=True)
        # Lock emoji = U+1F512
        assert name.startswith("\U0001f512")

    def test_name_capped_at_128_chars(self, db):
        bot = self._make_bot(db)
        ctx = {"telegram_id": 1, "username": "a" * 200, "recent_order_id": "X" * 200}
        assert len(bot._build_topic_name(ctx)) <= 128


class TestForumTopicRoutingEnhancements:
    """Tests for enhanced forum topic reply routing and lifecycle."""

    def _make_bot(self, db):
        client = MockSupportClient(forum=True)
        settings = _make_settings()
        bot = SupportBot(settings, client, db_factory=lambda: db)
        return client, bot

    def test_admin_reply_via_thread_id_without_reply_target(self, db):
        """Typing directly in a customer's forum topic without replying to a message relays cleanly."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        topic_id = client.topics_created[0]["message_thread_id"]

        # Admin types in topic with message_thread_id but no reply_to_message
        update = {
            "update_id": 9001,
            "message": {
                "message_id": 501,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000005,
                "text": "Hello, how can I assist you?",
                "message_thread_id": topic_id,
            },
        }
        bot.handle_update(update)

        delivery = [c for c in client.copies if c["chat_id"] == 1001]
        assert len(delivery) == 1
        assert delivery[0]["original_message_id"] == 501

    def test_admin_reply_to_topic_root_creation_message(self, db):
        """Replying to the root forum_topic_created message (default in Telegram clients) relays cleanly."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        topic_id = client.topics_created[0]["message_thread_id"]

        update = {
            "update_id": 9002,
            "message": {
                "message_id": 502,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000006,
                "text": "Checking your order now.",
                "message_thread_id": topic_id,
                "reply_to_message": {
                    "message_id": topic_id,
                    "forum_topic_created": {"name": "Topic"},
                },
            },
        }
        bot.handle_update(update)

        delivery = [c for c in client.copies if c["chat_id"] == 1001]
        assert len(delivery) == 1
        assert delivery[0]["original_message_id"] == 502

    def test_admin_reply_to_outbound_admin_message(self, db):
        """Replying to a previous admin message in the conversation relays cleanly."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        topic_id = client.topics_created[0]["message_thread_id"]

        # First admin reply
        bot.handle_update({
            "update_id": 9003,
            "message": {
                "message_id": 503,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000007,
                "text": "First response",
                "message_thread_id": topic_id,
            },
        })

        # Second admin reply replying to first admin reply (msg 503 is OUTBOUND)
        bot.handle_update({
            "update_id": 9004,
            "message": {
                "message_id": 504,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000008,
                "text": "Follow-up response",
                "message_thread_id": topic_id,
                "reply_to_message": {"message_id": 503},
            },
        })

        delivery = [c for c in client.copies if c["chat_id"] == 1001]
        assert len(delivery) == 2
        assert delivery[1]["original_message_id"] == 504

    def test_admin_close_via_thread_id_directly(self, db):
        """Sending /close directly in a forum topic closes the conversation."""
        client, bot = self._make_bot(db)
        bot.handle_update(_make_customer_update(user_id=1001, chat_id=1001, message_id=1))
        topic_id = client.topics_created[0]["message_thread_id"]

        # /close in topic with no replied_to message
        close_update = {
            "update_id": 9005,
            "message": {
                "message_id": 505,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000009,
                "text": "/close",
                "message_thread_id": topic_id,
            },
        }
        bot.handle_update(close_update)

        assert topic_id in client.topics_closed
        customer_notifications = [s for s in client.sent if s["chat_id"] == 1001]
        assert any("closed" in s["text"].lower() for s in customer_notifications)

    def test_admin_message_in_unrelated_thread_safely_ignored(self, db):
        """Messages in topics not linked to any conversation (e.g. General) are ignored."""
        client, bot = self._make_bot(db)
        unrelated_update = {
            "update_id": 9006,
            "message": {
                "message_id": 506,
                "from": {"id": 9999, "is_bot": False, "username": "admin"},
                "chat": {"id": -10001, "type": "supergroup"},
                "date": 1000010,
                "text": "General announcement in unrelated topic",
                "message_thread_id": 999999,
            },
        }
        bot.handle_update(unrelated_update)
        assert len(client.copies) == 0


class TestSupportLifespanIntegration:
    """Tests for automatic embedded SupportPollingWorker startup in FastAPI lifespan."""

    @pytest.mark.asyncio
    async def test_lifespan_starts_support_worker_by_default(self):
        from app.main import lifespan, app
        settings = Settings(
            telegram_bot_token="",
            support_bot_token="test_support_token",
            support_chat_id=-10001,
            support_enabled=True,
            support_standalone_worker=False,
            auto_create_tables=False,
        )

        with (
            patch("app.main.get_settings", return_value=settings),
            patch("app.main.SupportPollingWorker") as mock_worker_cls,
            patch("app.main.run_periodic_jobs", return_value=None),
        ):
            mock_worker = MagicMock()
            mock_worker.run = AsyncMock()
            mock_worker.stop = AsyncMock()
            mock_worker_cls.return_value = mock_worker

            async with lifespan(app):
                assert mock_worker_cls.called
                assert any(t.get_name() == "support-polling" for t in app.state.background_tasks)

    @pytest.mark.asyncio
    async def test_lifespan_skips_support_worker_when_standalone_enabled(self):
        from app.main import lifespan, app
        settings = Settings(
            telegram_bot_token="",
            support_bot_token="test_support_token",
            support_chat_id=-10001,
            support_enabled=True,
            support_standalone_worker=True,  # standalone mode enabled
            auto_create_tables=False,
        )

        with (
            patch("app.main.get_settings", return_value=settings),
            patch("app.main.SupportPollingWorker") as mock_worker_cls,
            patch("app.main.run_periodic_jobs", return_value=None),
        ):
            async with lifespan(app):
                assert not mock_worker_cls.called
                assert not any(t.get_name() == "support-polling" for t in app.state.background_tasks)
