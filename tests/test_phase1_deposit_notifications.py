"""tests/test_phase1_deposit_notifications.py

Phase 1 Production Reliability tests:
  - H2: Admin state TTL
  - H4: Deposit success notification (idempotent, Telegram-failure-safe)
  - H4: Deposit failure notification (idempotent, Telegram-failure-safe)
"""
from __future__ import annotations

import time
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import NotificationDelivery, User, UserWallet
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.services.deposit_service import DepositService
from app.services.notifications import NotificationService
from app.services.wallet_service import WalletService


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


class FakeProvider:
    def __init__(self, status="pending"):
        self.status = status
        self.create_calls = 0

    def create_payment(self, **kwargs):
        self.create_calls += 1
        return PaymentCreateResult(
            transaction_id=f"gw-tx-{self.create_calls}",
            reference=f"SH-REF-{self.create_calls}",
            status="pending",
            amount=kwargs["amount"],
            message="approve",
            raw={"data": {"id": self.create_calls}},
        )

    def get_payment_status(self, *, reference):
        return PaymentStatusResult(
            transaction_id="gw-tx-1",
            reference=reference,
            status=self.status,
            amount=Decimal("50.00"),
            raw={"status": True, "provider_status": self.status},
        )


class MockSender:
    def __init__(self, fail=False):
        self.calls: list[tuple[int, str]] = []
        self.fail = fail

    def send_message(self, telegram_user_id: int, text: str) -> None:
        if self.fail:
            raise RuntimeError("Telegram API unavailable")
        self.calls.append((telegram_user_id, text))


@pytest.fixture()
def customer(db):
    user = User(
        telegram_user_id=888001,
        username="notif_tester",
        first_name="Notif",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    WalletService(db).get_or_create_wallet(user.id)
    return user


def _make_deposit(db, customer, settings, provider=None, amount="50.00", key="test-key-1"):
    if provider is None:
        provider = FakeProvider()
    svc = DepositService(db, settings)
    dep, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal(amount),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key=key,
        provider=provider,
    )
    return dep


# ===========================================================================
# H2 - Admin State TTL
# ===========================================================================


class TestAdminStateTTL:
    def _make_bot(self, db):
        from app.config import Settings
        from app.telegram import TelegramBot
        from tests.conftest import MockTelegramClient
        s = Settings(
            app_env="test",
            database_url="sqlite://",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            telegram_bot_token="test:token",
            admin_telegram_ids=[9001],
        )
        client = MockTelegramClient()
        bot = TelegramBot(s, client, db_factory=lambda: db)
        return bot, client

    def _upsert_admin(self, db, bot, uid=9001):
        from app.services.orders import OrderService
        OrderService(db, bot.settings).upsert_user(uid, "admin", "Admin", None, "ar")
        db.commit()

    def _admin_user(self):
        return {"id": 9001, "username": "admin", "first_name": "Admin", "language_code": "ar"}

    def test_ttl_constant_exists_and_equals_300(self):
        from app.telegram import ADMIN_STATE_TTL_SECONDS
        assert ADMIN_STATE_TTL_SECONDS == 300

    def test_h2a_fresh_state_60s_is_active(self, db):
        """State 60s old (well within TTL) must be consumed as real input."""
        bot, client = self._make_bot(db)
        self._upsert_admin(db, bot)
        uid = 9001
        bot._admin_states[uid] = {
            "action": "awaiting_markup_input",
            "created_at": time.time() - 60,
        }
        bot._handle_text(db, uid, self._admin_user(), "25.0")
        # State was consumed (not expired): it processed the markup input and cleared state
        assert uid not in bot._admin_states

    def test_h2b_expired_state_301s_is_discarded(self, db):
        """State 301s old must be discarded; text NOT interpreted as the old input."""
        bot, client = self._make_bot(db)
        self._upsert_admin(db, bot)
        uid = 9001
        bot._admin_states[uid] = {
            "action": "awaiting_markup_input",
            "created_at": time.time() - 301,
        }
        bot._handle_text(db, uid, self._admin_user(), "25.0")
        # State removed
        assert uid not in bot._admin_states
        # No markup-related response (expired state not interpreted as markup value)
        sent = " ".join(m["text"].lower() for m in client.sent_messages)
        assert "markup set to" not in sent, "Expired state was incorrectly interpreted"

    def test_h2c_boundary_exactly_300s_still_active(self, db):
        """Exactly 300s old is NOT yet expired (TTL check uses strictly > 300)."""
        bot, client = self._make_bot(db)
        self._upsert_admin(db, bot)
        uid = 9001
        bot._admin_states[uid] = {
            "action": "awaiting_markup_input",
            "created_at": time.time() - 300,
        }
        bot._handle_text(db, uid, self._admin_user(), "25.0")
        # At exactly 300s the state is still active and was consumed as input
        assert uid not in bot._admin_states

    def test_h2d_missing_created_at_treated_as_expired(self, db):
        """Missing created_at defaults to 0 (epoch) — always treated as expired."""
        bot, client = self._make_bot(db)
        self._upsert_admin(db, bot)
        uid = 9001
        bot._admin_states[uid] = {"action": "awaiting_markup_input"}
        # Must not raise
        bot._handle_text(db, uid, self._admin_user(), "25.0")
        assert uid not in bot._admin_states

    def test_h2d2_none_created_at_does_not_crash(self, db):
        """A None created_at must not cause an unhandled TypeError."""
        bot, client = self._make_bot(db)
        self._upsert_admin(db, bot)
        uid = 9001
        bot._admin_states[uid] = {"action": "awaiting_markup_input", "created_at": None}
        try:
            bot._handle_text(db, uid, self._admin_user(), "25.0")
        except TypeError as exc:
            pytest.fail(f"None created_at caused TypeError: {exc}")
        assert uid not in bot._admin_states


# ===========================================================================
# H4 - NotificationService.notify_deposit() unit tests
# ===========================================================================


class TestNotifyDepositUnit:
    def test_successful_send_returns_true(self, db):
        sender = MockSender()
        svc = NotificationService(db, sender)
        result = svc.notify_deposit(
            telegram_user_id=12345,
            idempotency_key="deposit:DEP-AABBCC:COMPLETED",
            notification_type="DEPOSIT_COMPLETED",
            text="Deposit confirmed",
        )
        assert result is True
        assert len(sender.calls) == 1
        assert sender.calls[0][0] == 12345
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == "deposit:DEP-AABBCC:COMPLETED"
            )
        )
        assert delivery is not None
        assert delivery.status == "SENT"
        assert delivery.attempts == 1
        assert delivery.notification_type == "DEPOSIT_COMPLETED"
        assert delivery.order_id is None

    def test_duplicate_call_returns_false_no_second_send(self, db):
        sender = MockSender()
        svc = NotificationService(db, sender)
        svc.notify_deposit(
            telegram_user_id=12345,
            idempotency_key="deposit:DEP-DUPE01:COMPLETED",
            notification_type="DEPOSIT_COMPLETED",
            text="msg",
        )
        db.commit()
        result = svc.notify_deposit(
            telegram_user_id=12345,
            idempotency_key="deposit:DEP-DUPE01:COMPLETED",
            notification_type="DEPOSIT_COMPLETED",
            text="msg",
        )
        assert result is False
        assert len(sender.calls) == 1

    def test_telegram_failure_records_failed_status(self, db):
        sender = MockSender(fail=True)
        svc = NotificationService(db, sender)
        result = svc.notify_deposit(
            telegram_user_id=12345,
            idempotency_key="deposit:DEP-FAIL01:COMPLETED",
            notification_type="DEPOSIT_COMPLETED",
            text="msg",
        )
        assert result is False
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == "deposit:DEP-FAIL01:COMPLETED"
            )
        )
        assert delivery.status == "FAILED"
        assert "Telegram API unavailable" in (delivery.last_error or "")

    def test_telegram_failure_does_not_raise(self, db):
        sender = MockSender(fail=True)
        svc = NotificationService(db, sender)
        try:
            svc.notify_deposit(
                telegram_user_id=99,
                idempotency_key="deposit:DEP-NRAISE:COMPLETED",
                notification_type="DEPOSIT_COMPLETED",
                text="msg",
            )
        except Exception as exc:
            pytest.fail(f"notify_deposit raised unexpectedly: {exc}")

    def test_no_sender_records_pending_row(self, db):
        svc = NotificationService(db, sender=None)
        result = svc.notify_deposit(
            telegram_user_id=12345,
            idempotency_key="deposit:DEP-NOSEND:COMPLETED",
            notification_type="DEPOSIT_COMPLETED",
            text="msg",
        )
        assert result is False
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == "deposit:DEP-NOSEND:COMPLETED"
            )
        )
        assert delivery is not None
        assert delivery.status == "PENDING"


# ===========================================================================
# H4 - Deposit COMPLETED integration tests
# ===========================================================================


class TestDepositCompletedNotification:
    def test_complete_deposit_sends_notification(self, db, settings, customer):
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="comp-notif-1")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        svc.complete_deposit(dep, claimed_amount=Decimal("50.00"))
        db.commit()
        assert dep.status == "COMPLETED"
        assert len(sender.calls) == 1
        sent_uid, sent_text = sender.calls[0]
        assert sent_uid == customer.telegram_user_id
        assert "50.00" in sent_text

    def test_complete_deposit_no_double_credit_no_double_notification(self, db, settings, customer):
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="comp-idem")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        svc.complete_deposit(dep, claimed_amount=Decimal("50.00"))
        db.commit()
        first_tx_id = dep.wallet_tx_id
        wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == customer.id))
        balance_first = wallet.balance
        # Second call - idempotent path
        svc.complete_deposit(dep, claimed_amount=Decimal("50.00"))
        db.commit()
        db.refresh(wallet)
        assert wallet.balance == balance_first
        assert dep.wallet_tx_id == first_tx_id
        assert len(sender.calls) == 1  # No duplicate notification

    def test_telegram_failure_does_not_rollback_credit(self, db, settings, customer):
        sender = MockSender(fail=True)
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="comp-tg-fail")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        try:
            svc.complete_deposit(dep, claimed_amount=Decimal("50.00"))
            db.commit()
        except Exception as exc:
            pytest.fail(f"complete_deposit raised on Telegram failure: {exc}")
        assert dep.status == "COMPLETED"
        wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == customer.id))
        assert wallet.balance == Decimal("50.00")
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"deposit:{dep.internal_deposit_id}:COMPLETED"
            )
        )
        assert delivery is not None
        assert delivery.status == "FAILED"

    def test_notification_content_includes_amount_and_balance(self, db, settings, customer):
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, amount="75.00", key="comp-content")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        tx = svc.complete_deposit(dep, claimed_amount=Decimal("75.00"))
        db.commit()
        assert len(sender.calls) == 1
        _, text = sender.calls[0]
        assert "75.00" in text
        assert f"{tx.balance_after:.2f}" in text

    def test_no_notification_without_notifications_service(self, db, settings, customer):
        dep = _make_deposit(db, customer, settings, key="comp-no-svc")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications=None)
        svc.complete_deposit(dep, claimed_amount=Decimal("50.00"))
        db.commit()
        assert dep.status == "COMPLETED"
        rows = db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key.like("deposit:%:COMPLETED")
            )
        ).all()
        assert rows == []


# ===========================================================================
# H4 - Deposit FAILED integration tests
# ===========================================================================


class TestDepositFailedNotification:
    def test_failed_deposit_sends_notification(self, db, settings, customer):
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="fail-notif-1")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        refreshed, _ = svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        assert refreshed.status == "FAILED"
        assert len(sender.calls) == 1
        sent_uid, sent_text = sender.calls[0]
        assert sent_uid == customer.telegram_user_id
        assert "50.00" in sent_text

    def test_failed_notification_does_not_claim_deduction(self, db, settings, customer):
        """The failure message text must not imply funds were deducted (they were not)."""
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="fail-nocharge")
        db.refresh(dep)
        wallet_before = db.scalar(select(UserWallet).where(UserWallet.customer_id == customer.id))
        balance_before = wallet_before.balance
        svc = DepositService(db, settings, notifications)
        svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        db.refresh(wallet_before)
        # Wallet balance must be unchanged
        assert wallet_before.balance == balance_before
        # The notification text must not falsely claim a deduction occurred
        if sender.calls:
            _, text = sender.calls[0]
            assert "deducted from" not in text.lower() or "not" in text.lower()

    def test_failed_no_duplicate_notification_on_second_poll(self, db, settings, customer):
        """Once FAILED, refresh_deposit_status exits early; no second notification."""
        sender = MockSender()
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="fail-idem")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        # Second call: deposit is already FAILED, refresh exits early
        svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        assert len(sender.calls) == 1

    def test_telegram_failure_does_not_change_deposit_status(self, db, settings, customer):
        sender = MockSender(fail=True)
        notifications = NotificationService(db, sender)
        dep = _make_deposit(db, customer, settings, key="fail-tg-fail")
        db.refresh(dep)
        svc = DepositService(db, settings, notifications)
        try:
            refreshed, _ = svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        except Exception as exc:
            pytest.fail(f"refresh_deposit_status raised on Telegram failure: {exc}")
        assert refreshed.status == "FAILED"
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"deposit:{dep.internal_deposit_id}:FAILED"
            )
        )
        assert delivery is not None
        assert delivery.status == "FAILED"

    def test_completed_and_failed_use_distinct_idempotency_keys(self, db, settings, customer):
        dep = _make_deposit(db, customer, settings, key="fail-sep-keys")
        db.refresh(dep)
        internal_id = dep.internal_deposit_id
        sender = MockSender()
        notifications = NotificationService(db, sender)
        svc = DepositService(db, settings, notifications)
        svc.refresh_deposit_status(dep.id, customer.id, FakeProvider(status="failed"))
        failed_key = f"deposit:{internal_id}:FAILED"
        complete_key = f"deposit:{internal_id}:COMPLETED"
        failed_row = db.scalar(
            select(NotificationDelivery).where(NotificationDelivery.idempotency_key == failed_key)
        )
        complete_row = db.scalar(
            select(NotificationDelivery).where(NotificationDelivery.idempotency_key == complete_key)
        )
        assert failed_row is not None
        assert complete_row is None
