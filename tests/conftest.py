from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def auto_reset_capacity_cache():
    from app.services.capacity import SupplierCapacityService
    SupplierCapacityService.reset_cache()
    yield
    SupplierCapacityService.reset_cache()


_ORIG_TELEGRAM_CALL = None
_ORIG_SUPPORT_CALL = None

try:
    from app.telegram import TelegramClient as _TGClient
    from app.support_bot import SupportTelegramClient as _SuppClient
    _ORIG_TELEGRAM_CALL = _TGClient._call
    _ORIG_SUPPORT_CALL = _SuppClient._call
except Exception:
    pass


@pytest.fixture(autouse=True)
def guard_telegram_network_calls(monkeypatch):
    """Safety guard: prevent any unmocked HTTP requests to Telegram API during tests."""
    from app.telegram import TelegramClient
    from app.support_bot import SupportTelegramClient

    def _guarded_telegram_call(self, method: str, data: dict):
        raise RuntimeError(
            f"Blocked unmocked TelegramClient._call('{method}') during test execution. "
            "Please mock TelegramClient in tests."
        )

    def _guarded_support_call(self, method: str, data: dict):
        raise RuntimeError(
            f"Blocked unmocked SupportTelegramClient._call('{method}') during test execution. "
            "Please mock SupportTelegramClient or configure support_group_chat_id=None."
        )

    monkeypatch.setattr(TelegramClient, "_call", _guarded_telegram_call)
    monkeypatch.setattr(SupportTelegramClient, "_call", _guarded_support_call)


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="",
        payment_gateway_base_url="",
        payment_gateway_public_key="",
        payment_gateway_secret_key="",
        telegram_bot_token="test:token",
        support_bot_token="",
        support_group_chat_id=None,
        support_channel_chat_id=None,
        support_general_thread_id=None,
        default_currency="EGP",
        default_markup_type="fixed",
        default_markup_value=Decimal("10"),
        payment_gateway_fee_percent=3.0,
        default_payment_fee_percent=3.0,
        gateway_fee_fail_closed=False,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=Decimal("0"),
    )


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict] = []
        self.edited_messages: list[dict] = []
        self.answered_callbacks: list[dict] = []
        self.sent_documents: list[dict] = []

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat_id": telegram_user_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def send_document(
        self,
        telegram_user_id: int,
        document: Any,
        filename: str = "report.xlsx",
        caption: str | None = None,
        reply_markup: dict | None = None,
    ) -> dict:
        doc = {
            "message_id": len(self.sent_documents) + 100,
            "chat_id": telegram_user_id,
            "document": document,
            "filename": filename,
            "caption": caption,
            "reply_markup": reply_markup,
        }
        self.sent_documents.append(doc)
        return doc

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
def admin_bot_setup(db):
    from app.telegram import TelegramBot

    test_settings = Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="",
        payment_gateway_base_url="",
        payment_gateway_public_key="",
        payment_gateway_secret_key="",
        telegram_bot_token="test:token",
        admin_telegram_ids=[1001, 1002],
        markup_percent="20.0",
        min_profit_egp="50.0",
        gateway_fee_percent="2.0",
        gateway_minimum_price_egp="10.0",
        risk_reserve_egp="5.0",
    )
    client = MockTelegramClient()
    bot = TelegramBot(test_settings, client, db_factory=lambda: db)
    return test_settings, client, bot, db

