"""Unit tests for ProdSeller Telegram User Client (Phase 1).

TESTING INVARIANTS:
    - ZERO real network calls to Telegram.
    - ZERO connection to the real ProdSeller bot.
    - ZERO Binance transactions.
    - Deterministic mocked Telethon client and events.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telethon.errors import FloodWaitError, RPCError

from app.config import Settings
from app.integrations.prodseller_telegram import (
    MINIMUM_DEPOSIT_USDT,
    BinanceUIDExtractionError,
    InvalidAmountError,
    ProdSellerAuthenticationError,
    ProdSellerConcurrencyError,
    ProdSellerConfigError,
    ProdSellerConnectionError,
    ProdSellerConversationLock,
    ProdSellerConversationState,
    ProdSellerDepositContext,
    ProdSellerEntityNotFoundError,
    ProdSellerFloodWaitError,
    ProdSellerTelegramClient,
    ProdSellerTimeoutError,
    ProdSellerUnexpectedResponseError,
    extract_binance_uid,
    find_button,
    is_transaction_id_prompt,
    mask_uid,
    validate_and_format_amount,
)


# ===========================================================================
# 1. Binance UID Extraction & Validation Tests
# ===========================================================================

class TestBinanceUIDExtraction:
    def test_extract_uid_from_standard_prodseller_message(self):
        text = (
            "🔶 Binance Pay\n\n"
            "Send USDT to Binance Pay UID: 825959351\n"
            "Then send me the Order ID.\n\n"
            "💵 Minimum: $0.1\n\n"
            "💵 How much did you send? Enter the amount in USD (e.g. 50):"
        )
        uid = extract_binance_uid(text)
        assert uid == "825959351"

    def test_extract_uid_variations(self):
        assert extract_binance_uid("Binance Pay UID: 825959351") == "825959351"
        assert extract_binance_uid("binance pay uid: 65642879") == "65642879"
        assert extract_binance_uid("Binance UID: 9988776655") == "9988776655"
        assert extract_binance_uid("UID: 12345678") == "12345678"
        assert extract_binance_uid("Pay UID: 456789012") == "456789012"

    def test_extract_uid_empty_text_raises_error(self):
        with pytest.raises(BinanceUIDExtractionError, match="empty message text"):
            extract_binance_uid("")

    def test_extract_uid_missing_pattern_raises_error(self):
        text = "Welcome to the bot! Please choose an option below."
        with pytest.raises(BinanceUIDExtractionError, match="Failed to find Binance Pay UID pattern"):
            extract_binance_uid(text)

    def test_extract_uid_length_bounds(self):
        # Too short (< 6 digits)
        with pytest.raises(BinanceUIDExtractionError, match="outside valid bounds"):
            extract_binance_uid("Binance Pay UID: 12345")

        # Within bounds (6 digits)
        assert extract_binance_uid("Binance Pay UID: 123456") == "123456"

        # Within bounds (15 digits)
        assert extract_binance_uid("Binance Pay UID: 123456789012345") == "123456789012345"

        # Too long (> 15 digits)
        with pytest.raises(BinanceUIDExtractionError):
            extract_binance_uid("Binance Pay UID: 12345678901234567890")

    def test_mask_uid_protection(self):
        assert mask_uid("825959351") == "8259***51"
        assert mask_uid("123456") == "123***56"
        assert mask_uid("123") == "****"
        assert mask_uid("") == ""


# ===========================================================================
# 2. Amount Validation & Formatting Tests
# ===========================================================================

class TestAmountHandling:
    def test_valid_amount_formatting(self):
        assert validate_and_format_amount("1.5") == "1.5"
        assert validate_and_format_amount("1.50") == "1.5"
        assert validate_and_format_amount(Decimal("1.50")) == "1.5"
        assert validate_and_format_amount(Decimal("10.00")) == "10"
        assert validate_and_format_amount(10) == "10"
        assert validate_and_format_amount(0.1) == "0.1"
        assert validate_and_format_amount("50.25") == "50.25"

    def test_zero_amount_raises_error(self):
        with pytest.raises(InvalidAmountError, match="strictly positive"):
            validate_and_format_amount("0")
        with pytest.raises(InvalidAmountError, match="strictly positive"):
            validate_and_format_amount(Decimal("0.00"))

    def test_negative_amount_raises_error(self):
        with pytest.raises(InvalidAmountError, match="strictly positive"):
            validate_and_format_amount("-5.0")

    def test_below_minimum_amount_raises_error(self):
        with pytest.raises(InvalidAmountError, match="below ProdSeller minimum"):
            validate_and_format_amount("0.05")

    def test_malformed_amount_raises_error(self):
        with pytest.raises(InvalidAmountError, match="Invalid amount format"):
            validate_and_format_amount("invalid_amount")


# ===========================================================================
# 3. Message & Prompt Detection Tests
# ===========================================================================

class TestPromptDetection:
    def test_transaction_id_prompt_detection(self):
        msg = "📋 Please enter your transaction ID (TxHash / Order ID / Reference number):"
        assert is_transaction_id_prompt(msg) is True
        assert is_transaction_id_prompt("Enter your order id:") is True
        assert is_transaction_id_prompt("Send TxHash now") is True
        assert is_transaction_id_prompt("Reference number:") is True
        assert is_transaction_id_prompt("Welcome to the shop") is False

    def test_find_button(self):
        btn1 = MagicMock()
        btn1.text = "💰 Deposit"
        btn2 = MagicMock()
        btn2.text = "ℹ️ Balance"
        btn3 = MagicMock()
        btn3.text = "🔶 Binance Pay"

        msg = MagicMock()
        msg.buttons = [[btn1, btn2], [btn3]]

        assert find_button(msg, "deposit") == btn1
        assert find_button(msg, "Deposit") == btn1
        assert find_button(msg, "binance") == btn3
        assert find_button(msg, "unknown") is None
        assert find_button(None, "deposit") is None


# ===========================================================================
# 4. Configuration & App Isolation Tests
# ===========================================================================

class TestConfigurationAndIsolation:
    def test_app_starts_normally_without_prodseller_credentials(self):
        # Settings with empty optional telegram credentials must NOT fail
        s = Settings(
            telegram_api_id=None,
            telegram_api_hash="",
            prodseller_telegram_session="",
            prodseller_telegram_bot_username="",
        )
        assert s.prodseller_telegram_is_configured() is False

    def test_client_fails_clearly_only_when_credentials_missing(self):
        client = ProdSellerTelegramClient(
            api_id=None,
            api_hash="",
            session_string="",
            bot_username="",
        )
        with pytest.raises(ProdSellerConfigError) as exc_info:
            client.validate_configuration()

        err_msg = str(exc_info.value)
        assert "TELEGRAM_API_ID" in err_msg
        assert "TELEGRAM_API_HASH" in err_msg
        assert "PRODSELLER_TELEGRAM_SESSION" in err_msg
        assert "PRODSELLER_TELEGRAM_BOT_USERNAME" in err_msg


# ===========================================================================
# 5. Mocked Telethon Conversation Flow Tests
# ===========================================================================

class TestMockedConversationFlow:
    @pytest.fixture
    def mock_telethon_client(self):
        client = MagicMock()
        client.is_connected = MagicMock(return_value=True)
        client.connect = AsyncMock()
        client.disconnect = AsyncMock()
        client.is_user_authorized = AsyncMock(return_value=True)
        client.get_entity = AsyncMock(return_value=MagicMock(id=987654321, username="ProdSellerBot"))
        client.send_message = AsyncMock()
        return client

    @pytest.fixture
    def mock_lock(self):
        lock = MagicMock()
        lock.acquire = AsyncMock(return_value=True)
        lock.release = AsyncMock()
        return lock

    @pytest.mark.asyncio
    async def test_full_deposit_navigation_up_to_waiting_for_transaction_id(
        self, mock_telethon_client, mock_lock
    ):
        # Mock message 1: Main menu
        btn_deposit = MagicMock()
        btn_deposit.text = "💰 Deposit"
        btn_deposit.click = AsyncMock()
        msg_main = MagicMock(id=101, text="Welcome to ProdSeller Bot!")
        msg_main.buttons = [[btn_deposit]]

        # Mock message 2: Deposit payment method selection
        btn_binance = MagicMock()
        btn_binance.text = "🔶 Binance Pay"
        btn_binance.click = AsyncMock()
        msg_methods = MagicMock(id=102, text="Select payment method:")
        msg_methods.buttons = [[btn_binance]]

        # Mock message 3: Binance Pay prompt with dynamic UID
        btn_cancel = MagicMock()
        btn_cancel.text = "✖ Cancel"
        btn_cancel.click = AsyncMock()
        msg_binance_pay = MagicMock(
            id=103,
            text=(
                "🔶 Binance Pay\n\n"
                "Send USDT to Binance Pay UID: 825959351\n"
                "Then send me the Order ID.\n\n"
                "💵 Minimum: $0.1\n\n"
                "💵 How much did you send? Enter the amount in USD (e.g. 50):"
            ),
        )
        msg_binance_pay.buttons = [[btn_cancel]]

        # Mock message 4: Prompt for transaction ID after amount submitted
        msg_tx_prompt = MagicMock(
            id=104,
            text="📋 Please enter your transaction ID (TxHash / Order ID / Reference number):",
        )
        msg_tx_prompt.buttons = [[btn_cancel]]

        # Setup sequence of responses from get_messages
        mock_telethon_client.get_messages = AsyncMock(
            side_effect=[
                [msg_main],         # After /start
                [msg_methods],      # After clicking Deposit
                [msg_binance_pay],  # After clicking Binance Pay
                [msg_tx_prompt],    # After submitting amount
            ]
        )

        client = ProdSellerTelegramClient(
            api_id=123456,
            api_hash="hash123",
            session_string="session123",
            bot_username="ProdSellerBot",
            telethon_client=mock_telethon_client,
            lock=mock_lock,
            timeout_seconds=5.0,
        )

        # 1. Start deposit
        ctx = await client.start_deposit()

        assert ctx.provider == "prodseller"
        assert ctx.binance_uid == "825959351"
        assert ctx.state == ProdSellerConversationState.WAITING_FOR_AMOUNT
        assert client.state == ProdSellerConversationState.WAITING_FOR_AMOUNT
        assert mock_lock.acquire.called
        btn_deposit.click.assert_called_once()
        btn_binance.click.assert_called_once()

        # 2. Submit amount
        ctx_amount = await client.submit_amount(Decimal("1.50"))

        assert ctx_amount.binance_uid == "825959351"
        assert ctx_amount.amount_usdt == "1.5"
        assert ctx_amount.state == ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        assert client.state == ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        mock_telethon_client.send_message.assert_called_with(mock_telethon_client.get_entity.return_value, "1.5")

        # 3. Clean cancellation
        await client.cancel_deposit()
        assert client.state == ProdSellerConversationState.CANCELLED
        assert mock_lock.release.called
        btn_cancel.click.assert_called_once()

    @pytest.mark.asyncio
    async def test_unexpected_response_on_start_fails_safely(
        self, mock_telethon_client, mock_lock
    ):
        # Bot sends message without deposit button
        msg_weird = MagicMock(id=101, text="Unknown command", buttons=[])
        mock_telethon_client.get_messages = AsyncMock(return_value=[msg_weird])

        client = ProdSellerTelegramClient(
            api_id=123456,
            api_hash="hash123",
            session_string="session123",
            bot_username="ProdSellerBot",
            telethon_client=mock_telethon_client,
            lock=mock_lock,
            timeout_seconds=2.0,
        )

        with pytest.raises(ProdSellerUnexpectedResponseError, match="Deposit button not found"):
            await client.start_deposit()

        assert client.state == ProdSellerConversationState.FAILED
        assert mock_lock.release.called

    @pytest.mark.asyncio
    async def test_timeout_waiting_for_response(self, mock_telethon_client, mock_lock):
        # get_messages returns empty list
        mock_telethon_client.get_messages = AsyncMock(return_value=[])

        client = ProdSellerTelegramClient(
            api_id=123456,
            api_hash="hash123",
            session_string="session123",
            bot_username="ProdSellerBot",
            telethon_client=mock_telethon_client,
            lock=mock_lock,
            timeout_seconds=0.6,
        )

        with pytest.raises(ProdSellerTimeoutError, match="Timed out waiting"):
            await client.start_deposit()

        assert client.state == ProdSellerConversationState.FAILED
        assert mock_lock.release.called

    @pytest.mark.asyncio
    async def test_flood_wait_handled_safely(self, mock_telethon_client, mock_lock):
        btn_deposit = MagicMock()
        btn_deposit.text = "💰 Deposit"
        btn_deposit.click = AsyncMock(side_effect=FloodWaitError(request=None, capture=45))

        msg_main = MagicMock(id=101, text="Welcome", buttons=[[btn_deposit]])
        mock_telethon_client.get_messages = AsyncMock(return_value=[msg_main])

        client = ProdSellerTelegramClient(
            api_id=123456,
            api_hash="hash123",
            session_string="session123",
            bot_username="ProdSellerBot",
            telethon_client=mock_telethon_client,
            lock=mock_lock,
        )

        with pytest.raises(ProdSellerFloodWaitError) as exc_info:
            await client.start_deposit()

        assert exc_info.value.seconds == 45
        assert client.state == ProdSellerConversationState.FAILED
        assert mock_lock.release.called

    @pytest.mark.asyncio
    async def test_submit_amount_in_invalid_state_rejected(self, mock_telethon_client, mock_lock):
        client = ProdSellerTelegramClient(
            api_id=123456,
            api_hash="hash123",
            session_string="session123",
            bot_username="ProdSellerBot",
            telethon_client=mock_telethon_client,
            lock=mock_lock,
        )
        # In IDLE state, submitting amount must immediately raise
        with pytest.raises(ProdSellerUnexpectedResponseError, match="Cannot submit amount in state 'IDLE'"):
            await client.submit_amount("1.5")


# ===========================================================================
# 6. Concurrency Lock Tests
# ===========================================================================

class TestConcurrencyLock:
    @pytest.mark.asyncio
    async def test_lock_prevents_simultaneous_conversations(self):
        # In-memory lock test
        lock1 = ProdSellerConversationLock(lock_key="test_lock_key", redis_client=None)
        lock2 = ProdSellerConversationLock(lock_key="test_lock_key", redis_client=None)

        await lock1.acquire()
        assert lock1._is_acquired is True

        # Second lock acquisition must fail
        with pytest.raises(ProdSellerConcurrencyError, match="Another ProdSeller deposit conversation"):
            await lock2.acquire(wait_seconds=0.1)

        # Release first lock
        await lock1.release()
        assert lock1._is_acquired is False

        # Now second lock can acquire
        await lock2.acquire()
        assert lock2._is_acquired is True
        await lock2.release()


# ===========================================================================
# 7. Phase 2: Transaction ID Submission & Approval Tests
# ===========================================================================

class TestTransactionIdSubmission:
    @pytest.mark.asyncio
    async def test_submit_transaction_id_with_intermediate_verifying_message(self):
        """Submit Order ID -> 'Verifying...' -> 'Deposit Approved!' -> DEPOSIT_APPROVED."""
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        client._bot_entity = MagicMock()
        client._last_context = ProdSellerDepositContext(
            provider="prodseller",
            binance_uid="825959351",
            state=ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            amount_usdt="1.50",
        )

        msg_verifying = MagicMock()
        msg_verifying.id = 100
        msg_verifying.text = "Verifying your payment on Binance... please wait."

        msg_approved = MagicMock()
        msg_approved.id = 101
        msg_approved.text = "Deposit Approved!\nCredited: $1.50\nNew balance: $1.50"

        # Mock incoming messages sequence
        client._wait_for_next_message = AsyncMock(side_effect=[msg_verifying, msg_approved])

        ctx = await client.submit_transaction_id("457355940647018496")

        assert ctx.state == ProdSellerConversationState.DEPOSIT_APPROVED
        assert ctx.order_id == "457355940647018496"
        assert ctx.credited_amount == Decimal("1.50")
        assert ctx.reported_balance == Decimal("1.50")
        mock_telethon.send_message.assert_called_once_with(client._bot_entity, "457355940647018496")

    @pytest.mark.asyncio
    async def test_submit_transaction_id_direct_approval(self):
        """Submit Order ID -> direct 'Deposit Approved!' without intermediate message."""
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        client._bot_entity = MagicMock()
        client._last_context = ProdSellerDepositContext(
            provider="prodseller",
            binance_uid="825959351",
            state=ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            amount_usdt="5.00",
        )

        msg_approved = MagicMock()
        msg_approved.id = 200
        msg_approved.text = "Deposit Approved!\nCredited: $5.00\nNew balance: $12.50"

        client._wait_for_next_message = AsyncMock(return_value=msg_approved)

        ctx = await client.submit_transaction_id("457355940647018496")

        assert ctx.state == ProdSellerConversationState.DEPOSIT_APPROVED
        assert ctx.credited_amount == Decimal("5.00")
        assert ctx.reported_balance == Decimal("12.50")

    @pytest.mark.asyncio
    async def test_submit_empty_or_whitespace_order_id_raises_value_error(self):
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        client._last_context = MagicMock()

        with pytest.raises(ValueError, match="order_id cannot be empty"):
            await client.submit_transaction_id("")

        with pytest.raises(ValueError, match="order_id cannot be empty"):
            await client.submit_transaction_id("   ")

    @pytest.mark.asyncio
    async def test_submit_transaction_id_in_invalid_state_raises_error(self):
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.IDLE
        client._last_context = MagicMock()

        with pytest.raises(ProdSellerUnexpectedResponseError, match="Cannot submit transaction ID in state 'IDLE'"):
            await client.submit_transaction_id("457355940647018496")

    @pytest.mark.asyncio
    async def test_submit_transaction_id_bot_rejection_fails_safely(self):
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
        client._bot_entity = MagicMock()
        client._last_context = ProdSellerDepositContext(
            provider="prodseller",
            binance_uid="825959351",
            state=ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            amount_usdt="1.50",
        )

        msg_rejected = MagicMock()
        msg_rejected.id = 300
        msg_rejected.text = "Error: Invalid Binance transaction or payment expired."

        client._wait_for_next_message = AsyncMock(return_value=msg_rejected)

        with pytest.raises(ProdSellerUnexpectedResponseError, match="ProdSeller did not approve deposit"):
            await client.submit_transaction_id("457355940647018496")

        assert client._state == ProdSellerConversationState.FAILED

    @pytest.mark.asyncio
    async def test_submit_transaction_id_recovery_mode(self):
        mock_telethon = AsyncMock()
        mock_lock = AsyncMock(spec=ProdSellerConversationLock)

        client = ProdSellerTelegramClient(
            Settings(),
            telethon_client=mock_telethon,
            lock=mock_lock,
        )
        client._client = mock_telethon
        client._state = ProdSellerConversationState.IDLE
        client._bot_entity = MagicMock()
        client._last_context = None

        msg_approved = MagicMock()
        msg_approved.id = 400
        msg_approved.text = "Deposit Approved!\nCredited: $1.50\nNew balance: $1.50"
        client._wait_for_next_message = AsyncMock(return_value=msg_approved)

        ctx = await client.submit_transaction_id("457355940647018496", allow_recovery=True)
        assert ctx.state == ProdSellerConversationState.DEPOSIT_APPROVED
        assert ctx.order_id == "457355940647018496"

