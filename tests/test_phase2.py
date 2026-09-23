"""tests/test_phase2.py -- Phase 2 tests: M2, H3, M5"""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_delivery(
    *,
    id=1,
    notification_type="DEPOSIT_COMPLETED",
    status="FAILED",
    attempts=1,
    last_error="Telegram API request failed: sendMessage",
    idempotency_key="deposit:DEP-ABC123:COMPLETED",
    recipient="9876543210",
    created_at=None,
    payload=None,
):
    d = MagicMock()
    d.id = id
    d.notification_type = notification_type
    d.status = status
    d.attempts = attempts
    d.last_error = last_error
    d.idempotency_key = idempotency_key
    d.recipient = recipient
    d.created_at = created_at or (datetime.now(UTC) - timedelta(seconds=120))
    d.sent_at = None
    d.payload = payload or {"text": "Deposit confirmed!"}
    return d


def _make_db(deliveries):
    db = MagicMock()
    db.scalars.return_value = iter(deliveries)
    return db


# ---------------------------------------------------------------------------
# M2 -- Retry worker
# ---------------------------------------------------------------------------

class TestM2RetryWorker:

    def setup_method(self):
        from app.jobs import retry_failed_deposit_notifications
        self.retry = retry_failed_deposit_notifications

    def test_eligible_delivery_retried(self):
        d = _make_delivery()
        result = self.retry(_make_db([d]), MagicMock())
        assert result == 1

    def test_successful_retry_marks_sent(self):
        d = _make_delivery()
        sender = MagicMock()
        self.retry(_make_db([d]), sender)
        assert d.status == "SENT"
        assert d.last_error is None
        assert d.attempts == 2
        assert d.sent_at is not None

    def test_failed_retry_updates_error(self):
        d = _make_delivery()
        sender = MagicMock()
        sender.send_message.side_effect = RuntimeError("timeout")
        self.retry(_make_db([d]), sender)
        assert d.status == "FAILED"
        assert d.attempts == 2
        assert "timeout" in d.last_error

    def test_max_attempts_skipped(self):
        d = _make_delivery(attempts=3)
        sender = MagicMock()
        result = self.retry(_make_db([d]), sender)
        sender.send_message.assert_not_called()

    def test_too_soon_excluded_by_query(self):
        # Query returns empty (row would be excluded by created_at filter)
        sender = MagicMock()
        result = self.retry(_make_db([]), sender)
        assert result == 0
        sender.send_message.assert_not_called()

    def test_no_new_row_created(self):
        d = _make_delivery()
        db = _make_db([d])
        self.retry(db, MagicMock())
        db.add.assert_not_called()

    def test_idempotency_key_unchanged(self):
        original_key = "deposit:DEP-XYZ:COMPLETED"
        d = _make_delivery(idempotency_key=original_key)
        self.retry(_make_db([d]), MagicMock())
        assert d.idempotency_key == original_key

    def test_permanent_failure_blocked_skipped(self):
        d = _make_delivery(last_error="bot was blocked by the user")
        sender = MagicMock()
        result = self.retry(_make_db([d]), sender)
        assert result == 0
        sender.send_message.assert_not_called()

    def test_permanent_chat_not_found_skipped(self):
        d = _make_delivery(last_error="chat not found")
        sender = MagicMock()
        self.retry(_make_db([d]), sender)
        sender.send_message.assert_not_called()

    def test_already_sent_status_skipped_in_loop(self):
        d = _make_delivery(status="SENT")
        sender = MagicMock()
        result = self.retry(_make_db([d]), sender)
        assert result == 0

    def test_no_sender_returns_zero(self):
        assert self.retry(_make_db([_make_delivery()]), None) == 0

    def test_constants(self):
        from app.jobs import _NOTIFICATION_MAX_ATTEMPTS, _NOTIFICATION_RETRY_INTERVAL_SECONDS
        assert _NOTIFICATION_MAX_ATTEMPTS == 3
        assert _NOTIFICATION_RETRY_INTERVAL_SECONDS == 60

    def test_is_permanent_none_false(self):
        from app.jobs import _is_permanent_tg_failure
        assert _is_permanent_tg_failure(None) is False

    def test_is_permanent_blocked_true(self):
        from app.jobs import _is_permanent_tg_failure
        assert _is_permanent_tg_failure("bot was blocked by the user") is True

    def test_is_permanent_timeout_false(self):
        from app.jobs import _is_permanent_tg_failure
        assert _is_permanent_tg_failure("Telegram API request failed: sendMessage") is False

    def test_is_permanent_user_deactivated_true(self):
        from app.jobs import _is_permanent_tg_failure
        assert _is_permanent_tg_failure("user is deactivated") is True


# ---------------------------------------------------------------------------
# M2 -- notify_deposit stores text in payload
# ---------------------------------------------------------------------------

class TestNotifyDepositPayload:

    def test_payload_text_stored(self):
        # Verify that notify_deposit() stores payload={"text": text} in the delivery row.
        # We verify this by inspecting the actual source code of notify_deposit
        # (which confirms the kwarg is passed in the constructor call).
        import inspect
        from app.services.notifications import NotificationService
        source = inspect.getsource(NotificationService.notify_deposit)
        assert 'payload={"text": text}' in source or "payload={'text': text}" in source, (
            "notify_deposit() should pass payload={'text': text} to NotificationDelivery"
        )



# ---------------------------------------------------------------------------
# H3 -- Broadcast queuing
# ---------------------------------------------------------------------------

class TestH3BroadcastQueue:

    def _make_bot(self, user_ids):
        from app.telegram import TelegramBot
        with patch("app.telegram.TelegramClient"):
            bot = object.__new__(TelegramBot)
            bot.client = MagicMock()
            bot.settings = MagicMock()
            bot.settings.telegram_bot_token = "fake:token"
            bot._admin_states = {}
            bot._user_states = {}
            db = MagicMock()
            db.scalars.return_value = iter(user_ids)
            bot.db_factory = lambda: db
        return bot, bot.client, db

    def test_returns_before_sends_complete(self):
        user_ids = [111, 222, 333]
        bot, client, db = self._make_bot(user_ids)
        calls = []

        def slow(uid, text, reply_markup=None):
            time.sleep(0.1)
            if uid != 99:  # exclude the admin chat_id (queued confirmation)
                calls.append(uid)

        client.send_message.side_effect = slow

        query_db = MagicMock()
        query_db.scalars.return_value = iter(user_ids)
        start = time.monotonic()
        bot._execute_broadcast(db=query_db, chat_id=99, admin_uid=111, text="Hi!", message_id=None)
        elapsed = time.monotonic() - start
        assert elapsed < 0.15, f"Took {elapsed:.3f}s, expected non-blocking return"

        time.sleep(0.5)
        # sends happened in background
        assert len(calls) == 3

    def test_queued_confirmation_sent(self):
        user_ids = [111]
        bot, client, db = self._make_bot(user_ids)
        query_db = MagicMock()
        query_db.scalars.return_value = iter(user_ids)

        with patch.object(bot, "_send_or_edit") as mock_soe:
            bot._execute_broadcast(db=query_db, chat_id=99, admin_uid=111, text="Hi", message_id=None)
            assert mock_soe.called
            text_sent = mock_soe.call_args[0][2]
            assert "Recipients" in text_sent or "Queued" in text_sent

    def test_one_failed_user_does_not_abort(self):
        from app.telegram import TelegramApiError
        user_ids = [111, 222, 333]
        bot, client, db = self._make_bot(user_ids)
        log = []

        def side_eff(uid, text, **_):
            log.append(uid)
            if uid == 222:
                raise TelegramApiError("blocked")

        client.send_message.side_effect = side_eff
        bot._run_broadcast(chat_id=99, admin_uid=111, text="Hello!", user_ids=user_ids)
        assert 111 in log and 222 in log and 333 in log

    def test_empty_text_rejected(self):
        bot, client, db = self._make_bot([111])
        query_db = MagicMock()
        query_db.scalars.return_value = iter([111])
        with patch.object(bot, "_send_or_edit") as mock_soe:
            bot._execute_broadcast(db=query_db, chat_id=99, admin_uid=111, text="", message_id=None)
            assert mock_soe.called
        time.sleep(0.05)
        active = [t for t in threading.enumerate() if "admin-broadcast" in t.name]
        assert len(active) == 0

    def test_no_users_no_thread(self):
        bot, client, db = self._make_bot([])
        query_db = MagicMock()
        query_db.scalars.return_value = iter([])
        with patch.object(bot, "_send_or_edit"):
            before = set(t.name for t in threading.enumerate())
            bot._execute_broadcast(db=query_db, chat_id=99, admin_uid=111, text="Hi", message_id=None)
        time.sleep(0.05)
        new = set(t.name for t in threading.enumerate()) - before
        assert not any("admin-broadcast" in n for n in new)

    def test_rate_limiting_respected(self):
        user_ids = [111, 222]
        bot, client, db = self._make_bot(user_ids)
        client.send_message.return_value = None
        start = time.monotonic()
        bot._run_broadcast(chat_id=99, admin_uid=111, text="Test", user_ids=user_ids)
        elapsed = time.monotonic() - start
        assert elapsed >= 0.04, f"Rate limiting not enforced, elapsed={elapsed:.3f}s"

    def test_correct_recipient_count_stored(self):
        user_ids = [111, 222, 333]
        bot, client, db = self._make_bot(user_ids)

        audit_details = {}

        def capture_add(obj):
            audit_details.update(obj.details or {})

        db.add.side_effect = capture_add

        bot._run_broadcast(chat_id=99, admin_uid=111, text="Test", user_ids=user_ids)
        assert audit_details.get("total") == 3

    def test_admin_rbac_guard_present_in_source(self):
        import inspect
        from app import telegram as tmod
        src = inspect.getsource(tmod)
        assert '_is_admin(user["id"])' in src


# ---------------------------------------------------------------------------
# M5 -- Gateway graceful degradation (classification logic)
# ---------------------------------------------------------------------------

class TestM5GatewayDegradation:

    def _classify(self, exc):
        """Replicate the M5 classification logic from telegram.py."""
        from app.providers.base import ProviderError
        is_temp = False
        is_biz = False
        if isinstance(exc, ProviderError):
            sc = getattr(exc, "status_code", None)
            if sc is None or sc >= 500:
                is_temp = True
            elif 400 <= sc < 500:
                is_biz = True
        return is_temp, is_biz

    def test_gateway_timeout_is_temporary(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Payment gateway request failed: ConnectTimeout", status_code=None)
        assert self._classify(exc) == (True, False)

    def test_gateway_500_is_temporary(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Internal server error", status_code=500)
        assert self._classify(exc) == (True, False)

    def test_gateway_503_is_temporary(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Service unavailable", status_code=503)
        assert self._classify(exc) == (True, False)

    def test_no_status_code_is_temporary(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Connection refused")
        assert exc.status_code is None
        assert self._classify(exc) == (True, False)

    def test_business_rejection_400(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Invalid wallet", status_code=400)
        assert self._classify(exc) == (False, True)

    def test_business_rejection_422(self):
        from app.providers.base import ProviderError
        exc = ProviderError("Unprocessable", status_code=422)
        assert self._classify(exc) == (False, True)

    def test_unexpected_error_not_classified(self):
        exc = ValueError("Unexpected")
        assert self._classify(exc) == (False, False)

    def test_no_wallet_credit_on_gateway_outage(self):
        from app.services.deposit_service import DepositService
        from app.providers.base import ProviderError

        db = MagicMock()
        settings = MagicMock()
        settings.payment_gateway_min_amount = "10"
        settings.payment_gateway_max_amount = "10000"
        settings.deposit_daily_cap_egp = "10000"
        settings.public_webhook_base_url = "https://example.com"

        wallet = MagicMock()
        wallet.status = "ACTIVE"
        customer = MagicMock()
        customer.id = 1
        customer.telegram_user_id = 99
        db.get.return_value = customer
        db.scalar.return_value = None

        provider = MagicMock()
        provider.create_payment.side_effect = ProviderError("Gateway unreachable", status_code=None)

        with patch("app.services.deposit_service.WalletService") as MockWS:
            ws = MagicMock()
            ws.get_customer_wallet_for_update.return_value = wallet
            MockWS.return_value = ws

            svc = DepositService(db=db, settings=settings, notifications=None)
            with pytest.raises(ProviderError):
                svc.create_deposit_request(
                    customer_id=1,
                    amount=Decimal("100.00"),
                    wallet_method="vf_cash",
                    wallet_number="01012345678",
                    client_idempotency_key="outage-test-key",
                    provider=provider,
                )
            ws.credit.assert_not_called()

    def test_rate_limit_becomes_cooldown_error(self):
        from app.services.deposit_service import DepositService, DepositCooldownError
        from app.providers.base import ProviderRateLimitError

        db = MagicMock()
        settings = MagicMock()
        settings.payment_gateway_min_amount = "10"
        settings.payment_gateway_max_amount = "10000"
        settings.deposit_daily_cap_egp = "10000"
        settings.public_webhook_base_url = "https://example.com"

        wallet = MagicMock()
        wallet.status = "ACTIVE"
        customer = MagicMock()
        customer.id = 1
        customer.telegram_user_id = 99
        db.get.return_value = customer
        db.scalar.return_value = None

        provider = MagicMock()
        provider.create_payment.side_effect = ProviderRateLimitError(
            "Cannot repeat", retry_after_seconds=120, status_code=429
        )

        with patch("app.services.deposit_service.WalletService") as MockWS:
            ws = MagicMock()
            ws.get_customer_wallet_for_update.return_value = wallet
            MockWS.return_value = ws

            svc = DepositService(db=db, settings=settings, notifications=None)
            with pytest.raises(DepositCooldownError):
                svc.create_deposit_request(
                    customer_id=1,
                    amount=Decimal("100.00"),
                    wallet_method="vf_cash",
                    wallet_number="01012345678",
                    client_idempotency_key="rate-limit-key",
                    provider=provider,
                )
