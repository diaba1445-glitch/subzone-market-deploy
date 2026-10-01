"""ProdSeller Telegram User Client (MTProto Automation).

PHASE 1 IMPLEMENTATION — NO MONEY MOVEMENT.
Automates communication with the ProdSeller Telegram bot up to dynamic
Binance Pay UID extraction and amount submission, stopping safely before
sending any transaction ID or Binance funds.

Strictly separated from Binance payout logic and checkout business logic.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from telethon import TelegramClient, events
from telethon.errors import (
    AuthKeyError,
    FloodWaitError,
    RPCError,
    SessionPasswordNeededError,
    UserDeactivatedError,
)
from telethon.sessions import StringSession

from ...config import Settings, get_settings
from .exceptions import (
    BinanceUIDExtractionError,
    InvalidAmountError,
    ProdSellerAuthenticationError,
    ProdSellerConfigError,
    ProdSellerConnectionError,
    ProdSellerEntityNotFoundError,
    ProdSellerFloodWaitError,
    ProdSellerTelegramError,
    ProdSellerTimeoutError,
    ProdSellerUnexpectedResponseError,
)
from .lock import ProdSellerConversationLock

logger = logging.getLogger(__name__)

# Dynamic Binance UID regex: matches "Send USDT to Binance Pay UID: 825959351", "Binance Pay UID: ...", or "UID: ..."
_BINANCE_UID_REGEX = re.compile(
    r"(?:Binance\s+Pay\s+UID|Binance\s+UID|Pay\s+UID|UID)\s*:\s*([^\s\r\n]+)",
    re.IGNORECASE,
)

# Transaction ID prompt detection
_TX_ID_PROMPT_REGEX = re.compile(
    r"(?:transaction\s+id|txhash|order\s+id|reference\s+number)",
    re.IGNORECASE,
)

# Verification in progress prompt ("Verifying your payment on Binance... please wait.")
_VERIFYING_PAYMENT_REGEX = re.compile(
    r"verifying\s+your\s+payment\s+on\s+binance",
    re.IGNORECASE,
)

# Deposit approval header ("Deposit Approved!")
_DEPOSIT_APPROVED_REGEX = re.compile(
    r"deposit\s+approved",
    re.IGNORECASE,
)

# Credited amount ("Credited: $1.50" or "Credited: 1.50 USDT")
_CREDITED_AMOUNT_REGEX = re.compile(
    r"credited:\s*[\$]?([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)

# New balance ("New balance: $1.50" or "New balance: 1.50")
_REPORTED_BALANCE_REGEX = re.compile(
    r"new\s+balance:\s*[\$]?([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)

# Minimum deposit amount recognized from ProdSeller UI ($0.1)
MINIMUM_DEPOSIT_USDT = Decimal("0.1")


class ProdSellerConversationState(str, Enum):
    """Explicit lifecycle states for ProdSeller Telegram deposit conversations."""

    IDLE = "IDLE"
    MAIN_MENU = "MAIN_MENU"
    DEPOSIT_MENU = "DEPOSIT_MENU"
    BINANCE_PAY_SELECTED = "BINANCE_PAY_SELECTED"
    WAITING_FOR_AMOUNT = "WAITING_FOR_AMOUNT"
    WAITING_FOR_TRANSACTION_ID = "WAITING_FOR_TRANSACTION_ID"
    VERIFYING_IN_PROGRESS = "VERIFYING_IN_PROGRESS"
    DEPOSIT_APPROVED = "DEPOSIT_APPROVED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


def mask_uid(uid: str) -> str:
    """Mask a Binance UID for safe logging/display (e.g. 825959351 -> 8259***51)."""
    if not uid:
        return ""
    if len(uid) <= 4:
        return "****"
    prefix_len = min(4, len(uid) // 2)
    suffix_len = min(2, len(uid) - prefix_len - 1)
    mask_len = max(3, len(uid) - prefix_len - suffix_len)
    return f"{uid[:prefix_len]}{'*' * mask_len}{uid[-suffix_len:] if suffix_len > 0 else ''}"


def extract_binance_uid(text: str) -> str:
    """Extract and validate the dynamic Binance Pay UID from a ProdSeller bot message.

    Args:
        text: Message text from ProdSeller bot.

    Returns:
        Validated numeric Binance UID string.

    Raises:
        BinanceUIDExtractionError: If UID is missing, malformed, non-numeric, or outside valid length bounds.
    """
    if not text:
        raise BinanceUIDExtractionError("Cannot extract Binance UID from empty message text.")

    match = _BINANCE_UID_REGEX.search(text)
    if not match:
        raise BinanceUIDExtractionError(
            "Failed to find Binance Pay UID pattern in ProdSeller message."
        )

    uid = match.group(1).strip()
    if not uid.isdigit():
        raise BinanceUIDExtractionError(f"Extracted UID contains non-numeric characters: {mask_uid(uid)}")

    if not (6 <= len(uid) <= 15):
        raise BinanceUIDExtractionError(
            f"Extracted UID length ({len(uid)}) is outside valid bounds (6-15 digits): {mask_uid(uid)}"
        )

    return uid


def validate_and_format_amount(amount: Decimal | float | int | str) -> str:
    """Validate positive funding amount and format for ProdSeller.

    Args:
        amount: Requested deposit amount in USD/USDT.

    Returns:
        Cleanly formatted string (e.g. '1.5', '10', '50.25').

    Raises:
        InvalidAmountError: If amount is non-positive, below minimum, or invalid.
    """
    try:
        dec = Decimal(str(amount)).normalize()
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise InvalidAmountError(f"Invalid amount format: {amount!r}") from exc

    if dec <= Decimal("0"):
        raise InvalidAmountError(f"Amount must be strictly positive: {dec}")

    if dec < MINIMUM_DEPOSIT_USDT:
        raise InvalidAmountError(
            f"Amount {dec} is below ProdSeller minimum allowed (${MINIMUM_DEPOSIT_USDT})"
        )

    # Clean representation without scientific notation or spurious trailing zeros
    s = f"{dec:f}"
    if "." in s:
        formatted = s.rstrip("0").rstrip(".")
    else:
        formatted = s
    return formatted or "0"


def is_transaction_id_prompt(text: str) -> bool:
    """Return True if message text is asking for the transaction/order ID."""
    return bool(text and _TX_ID_PROMPT_REGEX.search(text))


def is_verifying_message(text: str) -> bool:
    """Return True if message text indicates Binance payment verification is in progress."""
    return bool(text and _VERIFYING_PAYMENT_REGEX.search(text))


def is_deposit_approved(text: str) -> bool:
    """Return True if message text indicates deposit was approved."""
    return bool(text and _DEPOSIT_APPROVED_REGEX.search(text))


def extract_credited_amount(text: str) -> Decimal | None:
    """Extract credited amount from ProdSeller approval message."""
    if not text:
        return None
    m = _CREDITED_AMOUNT_REGEX.search(text)
    if m:
        try:
            return Decimal(m.group(1))
        except Exception:
            return None
    return None


def extract_reported_balance(text: str) -> Decimal | None:
    """Extract new reported balance from ProdSeller approval message."""
    if not text:
        return None
    m = _REPORTED_BALANCE_REGEX.search(text)
    if m:
        try:
            return Decimal(m.group(1))
        except Exception:
            return None
    return None


def find_button(message: Any, substring: str) -> Any | None:
    """Find a button on a Telethon message whose text matches substring (case-insensitive)."""
    if not message or not getattr(message, "buttons", None):
        return None
    target = substring.lower()
    for row in message.buttons:
        for btn in row:
            btn_text = getattr(btn, "text", "") or ""
            if target in btn_text.lower():
                return btn
    return None


class ProdSellerDepositContext:
    """Structured result returned by the ProdSeller Telegram conversation."""

    def __init__(
        self,
        provider: str = "prodseller",
        binance_uid: str = "",
        state: ProdSellerConversationState = ProdSellerConversationState.WAITING_FOR_AMOUNT,
        amount_usdt: str | None = None,
        order_id: str | None = None,
        credited_amount: Decimal | None = None,
        reported_balance: Decimal | None = None,
        last_message_text: str = "",
        timestamp: float | None = None,
    ) -> None:
        self.provider = provider
        self.binance_uid = binance_uid
        self.state = state
        self.amount_usdt = amount_usdt
        self.order_id = order_id
        self.credited_amount = credited_amount
        self.reported_balance = reported_balance
        self.last_message_text = last_message_text
        self.timestamp = timestamp if timestamp is not None else time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "binance_uid": self.binance_uid,
            "masked_binance_uid": mask_uid(self.binance_uid),
            "state": self.state.value,
            "amount_usdt": self.amount_usdt,
            "order_id": self.order_id,
            "credited_amount": str(self.credited_amount) if self.credited_amount is not None else None,
            "reported_balance": str(self.reported_balance) if self.reported_balance is not None else None,
            "timestamp": self.timestamp,
        }

    def __repr__(self) -> str:
        return (
            f"<ProdSellerDepositContext provider={self.provider} "
            f"binance_uid={mask_uid(self.binance_uid)} state={self.state.value} "
            f"amount={self.amount_usdt} order_id={mask_uid(self.order_id or '')}>"
        )


class ProdSellerTelegramClient:
    """Dedicated client for automated conversations with the ProdSeller Telegram bot."""

    def __init__(
        self,
        api_id: int | None = None,
        api_hash: str | None = None,
        session_string: str | None = None,
        bot_username: str | None = None,
        timeout_seconds: float | None = None,
        settings: Settings | None = None,
        telethon_client: Any | None = None,
        lock: ProdSellerConversationLock | None = None,
    ) -> None:
        s = settings or get_settings()
        self.api_id = api_id if api_id is not None else s.telegram_api_id
        self.api_hash = api_hash if api_hash is not None else s.telegram_api_hash
        self.session_string = session_string if session_string is not None else s.prodseller_telegram_session
        self.bot_username = (
            bot_username if bot_username is not None else s.prodseller_telegram_bot_username
        ).strip().lstrip("@")
        self.timeout_seconds = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else getattr(s, "prodseller_telegram_timeout_seconds", 30.0)
        )

        self._custom_telethon_client = telethon_client
        self._client: TelegramClient | None = None
        self._bot_entity: Any | None = None
        self._lock = lock or ProdSellerConversationLock(timeout_seconds=int(self.timeout_seconds * 4))
        self._state: ProdSellerConversationState = ProdSellerConversationState.IDLE
        self._last_context: ProdSellerDepositContext | None = None
        self._current_message: Any | None = None

    @property
    def state(self) -> ProdSellerConversationState:
        return self._state

    def validate_configuration(self) -> None:
        """Validate that all required credentials and target bot settings are present.

        Raises:
            ProdSellerConfigError: If any required setting is missing or empty.
        """
        missing: list[str] = []
        if not self.api_id:
            missing.append("TELEGRAM_API_ID")
        if not self.api_hash:
            missing.append("TELEGRAM_API_HASH")
        if not self.session_string:
            missing.append("PRODSELLER_TELEGRAM_SESSION")
        if not self.bot_username:
            missing.append("PRODSELLER_TELEGRAM_BOT_USERNAME")

        if missing:
            raise ProdSellerConfigError(
                f"Missing required ProdSeller Telegram configuration: {', '.join(missing)}. "
                f"Please configure them in .env before using the Telegram client."
            )

    async def connect(self) -> None:
        """Connect to Telegram MTProto and resolve target bot entity.

        Raises:
            ProdSellerConfigError: If configuration is invalid.
            ProdSellerAuthenticationError: If the stored StringSession is invalid.
            ProdSellerEntityNotFoundError: If the target bot username does not exist.
            ProdSellerConnectionError: If connection fails.
        """
        if self._client is not None and self._client.is_connected():
            return

        self.validate_configuration()

        try:
            if self._custom_telethon_client is not None:
                self._client = self._custom_telethon_client
            else:
                self._client = TelegramClient(
                    StringSession(self.session_string),
                    int(self.api_id),  # type: ignore[arg-type]
                    self.api_hash,
                )

            await self._client.connect()

            if not await self._client.is_user_authorized():
                raise ProdSellerAuthenticationError(
                    "Telegram session is not authorized. "
                    "Run scripts/bootstrap_prodseller_session.py to generate a valid StringSession."
                )

            # Resolve bot entity
            try:
                self._bot_entity = await self._client.get_entity(self.bot_username)
            except Exception as exc:
                raise ProdSellerEntityNotFoundError(
                    f"Failed to resolve ProdSeller bot entity '@{self.bot_username}' on Telegram: {exc}"
                ) from exc

            logger.info("Connected to Telegram MTProto and resolved bot '@%s'", self.bot_username)

        except (ProdSellerConfigError, ProdSellerAuthenticationError, ProdSellerEntityNotFoundError):
            raise
        except (UserDeactivatedError, AuthKeyError) as exc:
            raise ProdSellerAuthenticationError(f"Telegram session rejected: {exc}") from exc
        except FloodWaitError as exc:
            raise ProdSellerFloodWaitError(exc.seconds) from exc
        except Exception as exc:
            raise ProdSellerConnectionError(f"Failed to connect to Telegram MTProto: {exc}") from exc

    async def disconnect(self) -> None:
        """Safely disconnect from Telegram."""
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._client = None
            self._bot_entity = None
        self._state = ProdSellerConversationState.IDLE
        logger.info("Disconnected from Telegram")

    async def _wait_for_next_message(self, previous_msg_id: int | None = None) -> Any:
        """Wait for the next message or edit from the ProdSeller bot."""
        start_time = asyncio.get_running_loop().time()

        while True:
            elapsed = asyncio.get_running_loop().time() - start_time
            if elapsed >= self.timeout_seconds:
                raise ProdSellerTimeoutError(
                    f"Timed out waiting for ProdSeller bot response after {self.timeout_seconds}s"
                )

            messages = await self._client.get_messages(self._bot_entity, limit=1)
            if messages:
                latest = messages[0]
                if previous_msg_id is None or latest.id != previous_msg_id:
                    return latest

            await asyncio.sleep(0.5)

    async def start_deposit(self) -> ProdSellerDepositContext:
        """Execute the safe deposit conversation sequence:
        
        1. Acquire conversation lock.
        2. Send /start.
        3. Detect Main Menu.
        4. Click 'Deposit'.
        5. Detect payment method menu.
        6. Click 'Binance Pay'.
        7. Read resulting message and extract dynamic Binance UID.
        8. Return ProdSellerDepositContext in WAITING_FOR_AMOUNT state.
        
        STOPS immediately BEFORE submitting any amount or transaction ID.
        """
        await self.connect()
        await self._lock.acquire()

        try:
            logger.info("Starting safe deposit conversation with ProdSeller bot")
            self._state = ProdSellerConversationState.IDLE

            # Step 1: Send /start
            await self._client.send_message(self._bot_entity, "/start")
            msg_main = await self._wait_for_next_message()
            self._current_message = msg_main
            self._state = ProdSellerConversationState.MAIN_MENU
            logger.info("ProdSeller main menu reached")

            # Step 2: Click 'Deposit' button
            btn_deposit = find_button(msg_main, "deposit")
            if not btn_deposit:
                # Some bots may show deposit as command or text
                raise ProdSellerUnexpectedResponseError(
                    "Deposit button not found in ProdSeller main menu."
                )

            prev_id = msg_main.id
            try:
                await btn_deposit.click()
            except FloodWaitError as exc:
                raise ProdSellerFloodWaitError(exc.seconds) from exc
            except RPCError as exc:
                logger.warning("Error clicking deposit button: %s", exc)

            # Wait for deposit menu / payment method selection
            msg_deposit = await self._wait_for_next_message(previous_msg_id=prev_id)
            self._current_message = msg_deposit
            self._state = ProdSellerConversationState.DEPOSIT_MENU
            logger.info("ProdSeller deposit menu reached")

            # Step 3: Click 'Binance Pay' button
            btn_binance = find_button(msg_deposit, "binance")
            if not btn_binance:
                raise ProdSellerUnexpectedResponseError(
                    "Binance Pay button not found in ProdSeller deposit menu."
                )

            prev_id = msg_deposit.id
            try:
                await btn_binance.click()
            except FloodWaitError as exc:
                raise ProdSellerFloodWaitError(exc.seconds) from exc
            except RPCError as exc:
                logger.warning("Error clicking Binance Pay button: %s", exc)

            # Wait for Binance Pay prompt message
            msg_binance_pay = await self._wait_for_next_message(previous_msg_id=prev_id)
            self._current_message = msg_binance_pay
            self._state = ProdSellerConversationState.BINANCE_PAY_SELECTED

            # Step 4: Extract dynamic Binance UID
            text = msg_binance_pay.text or ""
            uid = extract_binance_uid(text)
            logger.info(
                "Successfully extracted dynamic Binance UID: %s (State: WAITING_FOR_AMOUNT)",
                mask_uid(uid),
            )

            self._state = ProdSellerConversationState.WAITING_FOR_AMOUNT
            ctx = ProdSellerDepositContext(
                provider="prodseller",
                binance_uid=uid,
                state=self._state,
                amount_usdt=None,
                last_message_text=text,
            )
            self._last_context = ctx
            return ctx

        except Exception as exc:
            self._state = ProdSellerConversationState.FAILED
            await self._lock.release()
            if isinstance(exc, ProdSellerTelegramError):
                raise
            raise ProdSellerTelegramError(f"ProdSeller deposit conversation failed: {exc}") from exc

    async def submit_amount(self, amount: Decimal | float | int | str) -> ProdSellerDepositContext:
        """Submit the requested funding amount to ProdSeller and wait for the transaction-ID prompt.

        Args:
            amount: Explicit deposit amount in USD/USDT (must be positive, >= 0.1).

        Returns:
            ProdSellerDepositContext in WAITING_FOR_TRANSACTION_ID state.

        DOES NOT SUBMIT ANY TRANSACTION ID.
        DOES NOT SEND ANY BINANCE TRANSACTION.
        """
        if self._state != ProdSellerConversationState.WAITING_FOR_AMOUNT or not self._last_context:
            raise ProdSellerUnexpectedResponseError(
                f"Cannot submit amount in state '{self._state.value}'. Expected 'WAITING_FOR_AMOUNT'."
            )

        formatted_amount = validate_and_format_amount(amount)
        logger.info("Submitting deposit amount to ProdSeller: %s USDT", formatted_amount)

        try:
            prev_id = self._current_message.id if self._current_message else None
            await self._client.send_message(self._bot_entity, formatted_amount)

            # Wait for bot response asking for transaction ID
            msg_tx_prompt = await self._wait_for_next_message(previous_msg_id=prev_id)
            self._current_message = msg_tx_prompt
            text = msg_tx_prompt.text or ""

            if not is_transaction_id_prompt(text):
                raise ProdSellerUnexpectedResponseError(
                    f"Expected transaction ID prompt from ProdSeller, but received unexpected text: {text[:80]}..."
                )

            self._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
            logger.info(
                "ProdSeller transaction-ID prompt reached. STOPPING SAFELY — NO PAYMENT SENT."
            )

            ctx = ProdSellerDepositContext(
                provider="prodseller",
                binance_uid=self._last_context.binance_uid,
                state=self._state,
                amount_usdt=formatted_amount,
                last_message_text=text,
            )
            self._last_context = ctx
            return ctx

        except Exception as exc:
            self._state = ProdSellerConversationState.FAILED
            await self._lock.release()
            if isinstance(exc, ProdSellerTelegramError):
                raise
            raise ProdSellerTelegramError(f"Failed submitting amount to ProdSeller: {exc}") from exc

    async def submit_transaction_id(
        self,
        order_id: str,
        *,
        allow_recovery: bool = False,
    ) -> ProdSellerDepositContext:
        """Submit the actual Binance Order ID to ProdSeller bot and wait for verification.

        Args:
            order_id: Validated Binance provider Order ID (must be non-empty string).
            allow_recovery: If True, allows recovery from an existing persisted Order ID
                even if starting a fresh client instance.

        Returns:
            ProdSellerDepositContext in DEPOSIT_APPROVED state with credited_amount
            and reported_balance.

        Raises:
            ValueError: If order_id is empty or invalid.
            ProdSellerUnexpectedResponseError: If bot returns rejection or unparseable response.
            ProdSellerTimeoutError: If bot does not respond in time.
        """
        oid = str(order_id).strip()
        if not oid:
            raise ValueError("order_id cannot be empty")

        if allow_recovery and (not self._last_context or self._state == ProdSellerConversationState.IDLE):
            self._state = ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID
            self._last_context = ProdSellerDepositContext(
                provider="prodseller",
                binance_uid="",
                state=self._state,
                amount_usdt=None,
            )

        if self._state not in (
            ProdSellerConversationState.WAITING_FOR_TRANSACTION_ID,
            ProdSellerConversationState.VERIFYING_IN_PROGRESS,
        ) or not self._last_context:
            raise ProdSellerUnexpectedResponseError(
                f"Cannot submit transaction ID in state '{self._state.value}'. "
                "Expected 'WAITING_FOR_TRANSACTION_ID'."
            )

        logger.info("Submitting Binance Order ID to ProdSeller: %s", mask_uid(oid))

        try:
            prev_id = self._current_message.id if self._current_message else None
            # Send exactly the Order ID without modifying it
            await self._client.send_message(self._bot_entity, oid)

            # Wait for verification message ("Verifying your payment on Binance... please wait.")
            msg_verifying = await self._wait_for_next_message(previous_msg_id=prev_id)
            self._current_message = msg_verifying
            text_verifying = msg_verifying.text or ""

            if is_verifying_message(text_verifying):
                self._state = ProdSellerConversationState.VERIFYING_IN_PROGRESS
                logger.info("ProdSeller verification in progress...")
                # Now wait for the final outcome (approval or rejection)
                prev_id = msg_verifying.id
                msg_outcome = await self._wait_for_next_message(previous_msg_id=prev_id)
                self._current_message = msg_outcome
                text_outcome = msg_outcome.text or ""
            else:
                # Some bots may respond directly with approval or error without the intermediate text
                text_outcome = text_verifying
                msg_outcome = msg_verifying

            # Check for approval
            if is_deposit_approved(text_outcome):
                credited = extract_credited_amount(text_outcome)
                reported_bal = extract_reported_balance(text_outcome)

                self._state = ProdSellerConversationState.DEPOSIT_APPROVED
                logger.info(
                    "ProdSeller deposit approved! Credited: %s, Reported Balance: %s",
                    credited, reported_bal
                )

                ctx = ProdSellerDepositContext(
                    provider="prodseller",
                    binance_uid=self._last_context.binance_uid,
                    state=self._state,
                    amount_usdt=self._last_context.amount_usdt,
                    order_id=oid,
                    credited_amount=credited,
                    reported_balance=reported_bal,
                    last_message_text=text_outcome,
                )
                self._last_context = ctx
                return ctx

            # If not approved, check for failure
            logger.warning("ProdSeller response did not confirm approval: %r", text_outcome[:120])
            self._state = ProdSellerConversationState.FAILED
            raise ProdSellerUnexpectedResponseError(
                f"ProdSeller did not approve deposit: {text_outcome[:150]}"
            )

        except Exception as exc:
            self._state = ProdSellerConversationState.FAILED
            if isinstance(exc, ProdSellerTelegramError):
                raise
            raise ProdSellerTelegramError(f"Failed submitting transaction ID to ProdSeller: {exc}") from exc

    async def cancel_deposit(self) -> None:
        """Safely cancel an in-progress deposit on ProdSeller and release lock."""
        try:
            if self._current_message:
                cancel_btn = find_button(self._current_message, "cancel")
                if cancel_btn:
                    try:
                        await cancel_btn.click()
                        logger.info("Clicked Cancel on ProdSeller bot message")
                    except Exception as exc:
                        logger.warning("Failed clicking cancel button: %s", exc)

            self._state = ProdSellerConversationState.CANCELLED
            logger.info("ProdSeller deposit conversation cancelled")
        finally:
            await self._lock.release()

    async def __aenter__(self) -> ProdSellerTelegramClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if self._state not in (
                ProdSellerConversationState.CANCELLED,
                ProdSellerConversationState.FAILED,
                ProdSellerConversationState.DEPOSIT_APPROVED,
            ):
                await self.cancel_deposit()
        except Exception:
            pass
        finally:
            await self._lock.release()
            await self.disconnect()
