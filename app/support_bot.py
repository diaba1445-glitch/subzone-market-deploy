from __future__ import annotations

"""Support Relay Bot — app/support_bot.py

Architecture:
    SupportTelegramClient  — thin httpx wrapper for the Support Bot token.
    SupportBot             — stateless update handler (one handle_update call per Telegram update).
    SupportPollingWorker   — async polling loop, mirrors TelegramPollingWorker from telegram.py.

Message flow (Forum Topic mode):
    Customer msg 1 → create Forum Topic → copy msg into topic → SupportMessage record
    Customer msg N → find OPEN conversation → copy into existing topic
    Admin reply in topic → SupportMessage lookup → copy to customer

Relay mapping invariant:
    (support_chat_id, support_message_id) → customer_telegram_id  [via SupportMessage DB]
    The topic_id is used for SENDING into the right topic, not for customer identification.

Security:
    - Admin authorization uses numeric Telegram user ID only.
    - Username and display names are never used for authorization.
    - No bot tokens or credentials are logged.
    - Customer identification uses numeric telegram_id from the DB record.
"""

import asyncio
import logging
import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import DBAPIError  # exposes orig for pgcode

from .config import Settings
from .db import SessionLocal
from .models import SupportConversation, SupportMessage, SupportPurchaseInquiry
from .services.support import SupportService
from .services.support_purchase import purchase_inquiry_reference

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Telegram API client
# ---------------------------------------------------------------------------


class SupportApiError(RuntimeError):
    """Raised when the Telegram API returns an error for the Support Bot."""


class SupportTelegramClient:
    """Thin synchronous Telegram API client for the Support Bot.

    Uses a separate token from the Store Bot.  Provides copyMessage for
    media-agnostic relay, sendMessage for notifications, and Forum Topic
    management methods (createForumTopic, editForumTopic, closeForumTopic).
    """

    def __init__(self, token: str) -> None:
        if not token:
            raise SupportApiError("Support Bot token is not configured")
        # Token is never stored in a way that would be printed or logged.
        self._base_url = f"https://api.telegram.org/bot{token}"
        # Use a split timeout so that:
        #   - connect / write / pool use a short 10-second limit
        #   - read uses 15 seconds for normal API calls
        # get_updates() overrides the read timeout per-call so the Telegram
        # long-poll window fits comfortably.
        self._default_timeout = httpx.Timeout(connect=10, read=15, write=10, pool=10)
        self._client = httpx.Client(timeout=self._default_timeout)

    def _call(self, method: str, data: dict[str, Any]) -> Any:
        try:
            response = self._client.post(f"{self._base_url}/{method}", json=data)
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SupportApiError(f"Telegram API request failed: {method}") from exc
        if not payload.get("ok"):
            # Include HTTP status, Telegram error_code and description for diagnostics.
            # Never expose the bot token in the exception message.
            http_status = response.status_code
            tg_error_code = payload.get("error_code", "unknown")
            description = payload.get("description", "(no description)")
            raise SupportApiError(
                f"Telegram API rejected {method}: "
                f"http={http_status} code={tg_error_code} desc={description!r}"
            )
        return payload.get("result")

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: int | None = None,
        parse_mode: str | None = None,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_to_message_id:
            data["reply_to_message_id"] = reply_to_message_id
        if parse_mode:
            data["parse_mode"] = parse_mode
        if message_thread_id:
            data["message_thread_id"] = message_thread_id
        return self._call("sendMessage", data)

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        parse_mode: str | None = None,
    ) -> Any:
        data: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if parse_mode:
            data["parse_mode"] = parse_mode
        return self._call("editMessageText", data)

    def copy_message(
        self,
        chat_id: int,
        from_chat_id: int,
        message_id: int,
        reply_to_message_id: int | None = None,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        """Copy a message natively (media-agnostic, no re-upload).

        Returns {"message_id": <int>} on success.

        Forum Topic routing note (Bot API behaviour):
            copyMessage silently ignores the top-level message_thread_id field.
            The correct way to route a copied message into a Forum Topic is to
            use reply_parameters with the topic's root message_id (which equals
            message_thread_id) as the reply target.
            sendMessage correctly respects message_thread_id, so only copyMessage
            needs this workaround.
        """
        data: dict[str, Any] = {
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
        }
        if reply_to_message_id:
            data["reply_to_message_id"] = reply_to_message_id
        if message_thread_id:
            # Route into the Forum Topic via reply_parameters.
            # The topic root message always has message_id == message_thread_id.
            data["reply_parameters"] = {
                "message_id": message_thread_id,
                "chat_id": chat_id,
                "allow_sending_without_reply": True,
            }
        return self._call("copyMessage", data)

    def forward_message(
        self,
        chat_id: int,
        from_chat_id: int,
        message_id: int,
    ) -> dict[str, Any]:
        """Forward a message (shows original sender)."""
        data: dict[str, Any] = {
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
        }
        return self._call("forwardMessage", data)

    # ------------------------------------------------------------------
    # Forum Topic methods
    # ------------------------------------------------------------------

    def create_forum_topic(
        self,
        chat_id: int,
        name: str,
        icon_color: int | None = None,
    ) -> dict[str, Any]:
        """Create a new Forum Topic in a supergroup with Forums enabled.

        Returns the ForumTopic object, which contains message_thread_id.
        Raises SupportApiError if the chat is not a Forum supergroup.

        icon_color options: 0x6FB9F0 (blue), 0xFFD67E (yellow), 0xCB86DB (purple),
                            0x8EEE98 (green), 0xFF93B2 (pink), 0xFB6F5F (red).
        """
        data: dict[str, Any] = {"chat_id": chat_id, "name": name}
        if icon_color is not None:
            data["icon_color"] = icon_color
        return self._call("createForumTopic", data)

    def edit_forum_topic(
        self,
        chat_id: int,
        message_thread_id: int,
        name: str | None = None,
    ) -> bool:
        """Edit the name of an existing Forum Topic.  Returns True on success."""
        data: dict[str, Any] = {
            "chat_id": chat_id,
            "message_thread_id": message_thread_id,
        }
        if name is not None:
            data["name"] = name
        return bool(self._call("editForumTopic", data))

    def close_forum_topic(
        self,
        chat_id: int,
        message_thread_id: int,
    ) -> bool:
        """Close a Forum Topic (archives it in the group).  Returns True on success."""
        return bool(self._call("closeForumTopic", {
            "chat_id": chat_id,
            "message_thread_id": message_thread_id,
        }))

    def reopen_forum_topic(
        self,
        chat_id: int,
        message_thread_id: int,
    ) -> bool:
        """Reopen a previously closed Forum Topic.  Returns True on success."""
        return bool(self._call("reopenForumTopic", {
            "chat_id": chat_id,
            "message_thread_id": message_thread_id,
        }))

    def get_chat(self, chat_id: int) -> dict[str, Any]:
        """Return the Chat object for chat_id.  Used to verify is_forum."""
        return self._call("getChat", {"chat_id": chat_id})

    def get_updates(
        self, offset: int | None = None, timeout_seconds: int = 25
    ) -> list[dict[str, Any]]:
        """Long-poll Telegram for updates.

        The Telegram `timeout` parameter tells the server to hold the connection
        open for up to `timeout_seconds` before returning an empty list.
        The httpx read timeout must be strictly larger than that to avoid a
        ReadTimeout during a normal quiet polling cycle.

        We add a 15-second margin above the Telegram poll window.  With the
        default TELEGRAM_POLL_TIMEOUT_SECONDS=25 that gives a 40-second read
        deadline — comfortably above the 25-second Telegram hold.

        A ReadTimeout is treated as an empty result (no updates arrived) so
        the polling loop continues normally without logging a failure.
        """
        data: dict[str, Any] = {
            "timeout": timeout_seconds,
            "allowed_updates": ["message"],
        }
        if offset is not None:
            data["offset"] = offset
        call_timeout = httpx.Timeout(
            connect=10,
            read=timeout_seconds + 15,
            write=10,
            pool=10,
        )
        try:
            response = self._client.post(
                f"{self._base_url}/getUpdates",
                json=data,
                timeout=call_timeout,
            )
            payload = response.json()
        except httpx.ReadTimeout:
            logger.debug("support_poll_read_timeout: treating as empty result")
            return []
        except (httpx.HTTPError, ValueError) as exc:
            raise SupportApiError("Support Bot polling failed") from exc
        if not payload.get("ok"):
            raise SupportApiError(
                f"Support Bot polling rejected: {payload.get('description')}"
            )
        return payload.get("result") or []


# ---------------------------------------------------------------------------
# Forum Topic icon color constant
# ---------------------------------------------------------------------------

TOPIC_COLOR_GREEN = 0x8EEE98  # green — used for OPEN conversations


# ---------------------------------------------------------------------------
# Supported media types
# ---------------------------------------------------------------------------

RELAYABLE_MEDIA = frozenset(
    ["photo", "video", "document", "audio", "voice", "sticker", "animation"]
)


# ---------------------------------------------------------------------------
# Support Bot
# ---------------------------------------------------------------------------


class SupportBot:
    """Stateless support relay bot with Forum Topic support.

    Single entry point: handle_update(update) dispatches to the correct handler.
    Maintains no in-memory state beyond the DB session factory.

    Forum Topic mode:
        - Each new SupportConversation gets its own Telegram Forum Topic.
        - The topic's message_thread_id is persisted as support_topic_id.
        - Customer messages are copied into the topic using message_thread_id.
        - Admin replies are routed via (support_chat_id, support_message_id) DB mapping.
        - Topic naming: "🟢 @username — #ORDER_ID" or "🟢 @username — New Customer"

    Graceful degradation:
        - If the support chat is not a Forum supergroup, topic creation fails.
          The bot logs a clear warning and continues relaying without topics.
        - Existing conversations without a topic_id get a new topic on the next message.
    """

    def __init__(
        self,
        settings: Settings,
        client: SupportTelegramClient,
        db_factory: Any | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.db_factory = db_factory or SessionLocal

    # ------------------------------------------------------------------
    # Authorization
    # ------------------------------------------------------------------

    def _is_support_admin(self, telegram_user_id: int) -> bool:
        """True if user is in the effective support admin list."""
        result = telegram_user_id in self.settings.effective_support_admin_ids()
        logger.debug("SUPPORT_AUTH_CHECK user_id=%s is_admin=%s", telegram_user_id, result)
        return result

    # ------------------------------------------------------------------
    # Main dispatcher
    # ------------------------------------------------------------------

    def handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message") or {}
        if not message:
            return

        user = message.get("from") or {}
        user_id: int | None = user.get("id")
        chat_id: int | None = (message.get("chat") or {}).get("id")

        if not user_id or not chat_id:
            return

        if user.get("is_bot"):
            return

        support_chat_id = self.settings.support_chat_id

        if support_chat_id and chat_id == support_chat_id:
            self._handle_support_chat_message(message, user, chat_id)
            return

        self._handle_customer_message(message, user, chat_id)

    # ------------------------------------------------------------------
    # Customer-side handler
    # ------------------------------------------------------------------

    def _handle_customer_message(
        self, message: dict[str, Any], user: dict[str, Any], chat_id: int
    ) -> None:
        user_id: int = user["id"]
        text = str(message.get("text") or "").strip()
        message_id: int = message.get("message_id", 0)

        start_match = re.fullmatch(r"/start(?:@\w+)?\s+purchase_(\d+)", text, flags=re.IGNORECASE)
        if start_match:
            self._handle_support_purchase_start(
                chat_id=chat_id,
                user=user,
                customer_message_id=message.get("message_id"),
                inquiry_id=int(start_match.group(1)),
            )
            return

        if re.match(r"^/(?:start|help)(?:@\w+)?(?:\s|$)", text, flags=re.IGNORECASE):
            self._send_welcome(chat_id)
            return

        support_chat_id = self.settings.support_chat_id
        if not support_chat_id:
            logger.warning("support_chat_id_not_configured: user_id=%s", user_id)
            self._send_safe(
                chat_id,
                "⚠️ Support is not available at this time. Please try again later.",
            )
            return

        db = self.db_factory()
        should_close = self.db_factory is SessionLocal
        try:
            svc = SupportService(db)
            logger.debug("DIAG step=get_or_create_conversation user_id=%s", user_id)
            conv, is_new_conversation = svc.get_or_create_conversation(user_id)
            logger.debug("DIAG step=got_conversation conv_id=%s is_new=%s topic_id=%s",
                         conv.id, is_new_conversation, conv.support_topic_id)

            # Always fetch customer context — needed for topic name and header
            logger.debug("DIAG step=get_customer_context user_id=%s", user_id)
            ctx = svc.get_customer_context(user_id)

            # --- Resolve or create a Forum Topic for this conversation ---
            # Case 1: brand-new conversation → create topic
            # Case 2: existing conversation with topic_id → use it
            # Case 3: existing conversation without topic_id (pre-forum) → create now
            topic_id: int | None = conv.support_topic_id
            if topic_id is None:
                topic_name = self._build_topic_name(ctx)
                topic_id = self._create_topic_safe(support_chat_id, topic_name)
                if topic_id is not None:
                    logger.debug("DIAG step=set_topic_id conv_id=%s topic_id=%s", conv.id, topic_id)
                    svc.set_topic_id(conv.id, topic_id)

            # --- Copy the actual customer message into the Forum Topic ---
            # This is the canonical relay target that admins press Reply on.
            logger.debug("DIAG step=copy_message user_id=%s topic_id=%s", user_id, topic_id)
            try:
                copy_result = self.client.copy_message(
                    chat_id=support_chat_id,
                    from_chat_id=chat_id,
                    message_id=message_id,
                    message_thread_id=topic_id,
                )
            except SupportApiError as exc:
                logger.warning("support_copy_message_failed: user_id=%s exc=%s", user_id, exc)
                self._send_safe(
                    chat_id,
                    "⚠️ We could not deliver your message. Please try again.",
                )
                return

            support_msg_id: int = copy_result["message_id"]

            # Persist relay mapping — idempotency guard inside SupportService
            logger.debug("DIAG step=record_inbound conv_id=%s support_msg_id=%s", conv.id, support_msg_id)
            mapping = svc.record_inbound_message(
                conversation_id=conv.id,
                customer_telegram_id=user_id,
                customer_message_id=message_id,
                support_chat_id=support_chat_id,
                support_message_id=support_msg_id,
            )

            if mapping is None:
                return  # duplicate update, already relayed

            # --- Context header AFTER the copied message on new conversation opening ---
            # Informational only — NOT the reply target. Sent once on first message.
            if is_new_conversation:
                header = self._build_context_header(ctx, conv, is_new_conversation)
                try:
                    self.client.send_message(
                        chat_id=support_chat_id,
                        text=header,
                        reply_to_message_id=support_msg_id,
                        message_thread_id=topic_id,
                    )
                except SupportApiError as exc:
                    logger.warning("support_context_header_failed: %s", exc)

            logger.debug("DIAG step=commit conv_id=%s", conv.id)
            db.commit()


            # Notify the customer on first message only
            if is_new_conversation:
                self._send_safe(
                    chat_id,
                    "🟢 Your message has been delivered to our support team.\n\n"
                    "Someone from our support team will reply here as soon as possible.",
                )

        except SQLAlchemyError as db_exc:
            # DIAGNOSTIC: capture exact exception type + PostgreSQL pgcode for Railway logs.
            exc_type = type(db_exc).__name__
            pgcode = None
            if isinstance(db_exc, DBAPIError) and db_exc.orig is not None:
                pgcode = getattr(db_exc.orig, "pgcode", None)
            logger.error(
                "support_db_error: user_id=%s exc_type=%s pgcode=%s msg=%s",
                user_id,
                exc_type,
                pgcode,
                str(db_exc)[:300],  # truncated — never contains secrets
                exc_info=True,
            )
            db.rollback()
            self._send_safe(chat_id, "\u26a0\ufe0f Something went wrong. Please try again later.")
        finally:
            if should_close:
                db.close()

    def _handle_support_purchase_start(
        self,
        chat_id: int,
        user: dict[str, Any],
        customer_message_id: int | None,
        inquiry_id: int,
    ) -> None:
        """Attach a support-first purchase request to the normal reply relay."""
        customer_telegram_id = int(user["id"])
        support_chat_id = self.settings.support_chat_id
        db = self.db_factory()
        should_close = self.db_factory is SessionLocal
        try:
            inquiry = db.get(SupportPurchaseInquiry, inquiry_id)
            if inquiry is None or inquiry.telegram_user_id != customer_telegram_id:
                self._send_safe(chat_id, "⚠️ Purchase request not found. Please return to the store and try again.")
                return
            if not support_chat_id:
                self._send_safe(
                    chat_id,
                    f"Your request {purchase_inquiry_reference(inquiry.id)} is registered. Support chat is temporarily unavailable; please share this reference with support.",
                )
                return
            if inquiry.support_message_id and inquiry.support_chat_id == support_chat_id:
                self._send_safe(
                    chat_id,
                    f"Your request {purchase_inquiry_reference(inquiry.id)} is already connected to support. Send your message here and the team will reply.",
                )
                return

            service = SupportService(db)
            conversation, is_new_conversation = service.get_or_create_conversation(customer_telegram_id)
            context = service.get_customer_context(customer_telegram_id)
            topic_id = conversation.support_topic_id
            if topic_id is None:
                display_name = context.get("username") or context.get("first_name") or str(customer_telegram_id)
                topic_name = f"🛍 @{display_name} — {purchase_inquiry_reference(inquiry.id)}"
                topic_id = self._create_topic_safe(support_chat_id, topic_name)
                if topic_id is not None:
                    service.set_topic_id(conversation.id, topic_id)

            checkout_details = f"Checkout details: {inquiry.admin_note}\n" if inquiry.admin_note else ""
            request_text = (
                "🛍 SUPPORT PURCHASE REQUEST\n"
                f"Reference: {purchase_inquiry_reference(inquiry.id)}\n"
                f"Customer: @{context.get('username') or 'no_username'} (Telegram ID {customer_telegram_id})\n"
                f"Product: {inquiry.product_name}\n"
                f"Quantity: {inquiry.quantity}\n"
                + checkout_details
                + "Payment: confirm with customer\n"
                + "Delivery: manual by support"
            )
            try:
                sent = self.client.send_message(
                    chat_id=support_chat_id,
                    text=request_text,
                    message_thread_id=topic_id,
                )
            except SupportApiError as exc:
                logger.warning("support_purchase_forward_failed: inquiry_id=%s exc=%s", inquiry.id, exc)
                self._send_safe(
                    chat_id,
                    f"Your request {purchase_inquiry_reference(inquiry.id)} is saved, but we could not open the support thread. Please send this reference to support.",
                )
                return

            support_message_id = int(sent["message_id"])
            service.record_inbound_message(
                conversation_id=conversation.id,
                customer_telegram_id=customer_telegram_id,
                customer_message_id=int(customer_message_id) if customer_message_id else None,
                support_chat_id=support_chat_id,
                support_message_id=support_message_id,
            )
            inquiry.support_conversation_id = conversation.id
            inquiry.support_chat_id = support_chat_id
            inquiry.support_message_id = support_message_id
            if inquiry.status == "NEW":
                inquiry.status = "IN_PROGRESS"
            if is_new_conversation:
                header = self._build_context_header(context, conversation, is_new_conversation)
                self._send_safe(
                    support_chat_id,
                    header,
                    reply_to_message_id=support_message_id,
                    message_thread_id=topic_id,
                )
            db.commit()
            self._send_safe(
                chat_id,
                f"Your request {purchase_inquiry_reference(inquiry.id)} is connected to support. Send your message here and the team will reply.",
            )
        except Exception:
            db.rollback()
            logger.exception("support_purchase_start_failed: inquiry_id=%s customer_id=%s", inquiry_id, customer_telegram_id)
            self._send_safe(chat_id, "⚠️ We could not connect this request to support. Please try again or send support your request reference.")
        finally:
            if should_close:
                db.close()

    # ------------------------------------------------------------------
    # Support-chat-side handler
    # ------------------------------------------------------------------

    def _handle_support_chat_message(
        self, message: dict[str, Any], user: dict[str, Any], chat_id: int
    ) -> None:
        user_id: int = user["id"]
        text = str(message.get("text") or "").strip()
        message_id: int = message.get("message_id", 0)
        reply_to = message.get("reply_to_message") or {}
        replied_msg_id: int | None = reply_to.get("message_id")
        thread_id: int | None = message.get("message_thread_id")

        if text.lower() == "/close":
            if not self._is_support_admin(user_id):
                logger.info("support_close_unauthorized: user_id=%s", user_id)
                return
            self._handle_admin_close(message, user, chat_id, thread_id)
            return

        if not self._is_support_admin(user_id):
            return

        if replied_msg_id is not None or thread_id is not None:
            self._handle_admin_reply(message, user, chat_id, replied_msg_id, message_id, thread_id)
            return

    def _handle_admin_reply(
        self,
        message: dict[str, Any],
        user: dict[str, Any],
        support_chat_id: int,
        replied_msg_id: int | None,
        admin_msg_id: int,
        thread_id: int | None = None,
    ) -> None:
        """Relay an admin reply to the correct customer.

        Routing strategy:
        1. Exact message mapping: looks up (support_chat_id, support_message_id) in SupportMessage.
           Supports replies to both inbound customer messages and outbound admin messages.
        2. Forum Topic thread fallback: if replying within a forum topic (thread_id is set) and
           the replied-to message is not mapped (e.g. topic header, root topic creation message,
           or direct topic message), resolves the conversation linked to that topic.
        """
        admin_id: int = user["id"]

        db = self.db_factory()
        should_close = self.db_factory is SessionLocal
        try:
            svc = SupportService(db)
            customer_id: int | None = None
            conv: SupportConversation | None = None

            if replied_msg_id is not None:
                mapping = svc.get_mapping_by_support_message(support_chat_id, replied_msg_id)
                if not mapping:
                    mapping = db.scalar(
                        select(SupportMessage)
                        .where(
                            SupportMessage.support_chat_id == support_chat_id,
                            SupportMessage.support_message_id == replied_msg_id,
                        )
                        .limit(1)
                    )
                if mapping:
                    customer_id = mapping.customer_telegram_id
                    conv = db.get(SupportConversation, mapping.conversation_id)

            if conv is None and thread_id is not None:
                conv = db.scalar(
                    select(SupportConversation)
                    .where(
                        SupportConversation.support_topic_id == thread_id,
                    )
                    .order_by(SupportConversation.created_at.desc())
                    .limit(1)
                )
                if conv:
                    customer_id = conv.customer_telegram_id

            if not conv or not customer_id:
                logger.info(
                    "support_reply_no_mapping: chat=%s msg=%s thread=%s admin=%s",
                    support_chat_id, replied_msg_id, thread_id, admin_id,
                )
                return

            if conv.status == "CLOSED":
                self._send_safe(
                    support_chat_id,
                    "⚠️ This conversation is already closed. The customer did not receive this message.\n\n"
                    "The customer's next message will start a new conversation.",
                    reply_to_message_id=admin_msg_id,
                    message_thread_id=conv.support_topic_id,
                )
                return

            try:
                customer_copy = self.client.copy_message(
                    chat_id=customer_id,
                    from_chat_id=support_chat_id,
                    message_id=admin_msg_id,
                )
            except SupportApiError as exc:
                logger.warning("support_admin_copy_failed: customer_id=%s exc=%s", customer_id, exc)
                self._send_safe(
                    support_chat_id,
                    "⚠️ Could not deliver your message to the customer.\n\n"
                    "They may have blocked the Support Bot.",
                    reply_to_message_id=admin_msg_id,
                    message_thread_id=conv.support_topic_id if conv else None,
                )
                return

            svc.record_outbound_message(
                conversation_id=conv.id,
                customer_telegram_id=customer_id,
                support_chat_id=support_chat_id,
                support_message_id=admin_msg_id,
            )

            # For media: send a "Support:" label so the customer knows the source
            customer_msg_id = customer_copy.get("message_id")
            text_content = str(message.get("text") or "").strip()
            if not text_content and customer_msg_id:
                try:
                    self.client.send_message(
                        chat_id=customer_id,
                        text="👨‍💻 Support:",
                        reply_to_message_id=customer_msg_id,
                    )
                except SupportApiError:
                    pass

            db.commit()

            logger.info(
                "support_admin_reply_relayed",
                extra={
                    "fields": {
                        "admin_id": admin_id,
                        "customer_id": customer_id,
                        "conversation_id": conv.id if conv else None,
                        "topic_id": conv.support_topic_id if conv else None,
                    }
                },
            )

        except SQLAlchemyError:
            logger.exception("support_admin_reply_db_error: admin_id=%s", admin_id)
            db.rollback()
        finally:
            if should_close:
                db.close()

    def _handle_admin_close(
        self,
        message: dict[str, Any],
        user: dict[str, Any],
        support_chat_id: int,
        thread_id: int | None = None,
    ) -> None:
        """Handle /close from an authorized support admin.

        Steps:
          1. Resolve conversation from replied-to message mapping OR forum topic thread_id.
          2. Mark conversation CLOSED in DB.
          3. Rename Forum Topic to 🔒 ... (cosmetic only).
          4. Close/archive the Forum Topic via Telegram API.
          5. Notify admin in the topic.
          6. Notify customer in their private chat.
        """
        admin_id: int = user["id"]
        message_id: int = message.get("message_id", 0)
        reply_to = message.get("reply_to_message") or {}
        replied_msg_id: int | None = reply_to.get("message_id")

        db = self.db_factory()
        should_close = self.db_factory is SessionLocal
        try:
            svc = SupportService(db)
            conv_id: int | None = None

            if replied_msg_id is not None:
                mapping = svc.get_mapping_by_support_message(support_chat_id, replied_msg_id)
                if not mapping:
                    mapping = db.scalar(
                        select(SupportMessage)
                        .where(
                            SupportMessage.support_chat_id == support_chat_id,
                            SupportMessage.support_message_id == replied_msg_id,
                        )
                        .limit(1)
                    )
                if mapping:
                    conv_id = mapping.conversation_id

            if conv_id is None and thread_id is not None:
                conv_record = db.scalar(
                    select(SupportConversation)
                    .where(
                        SupportConversation.support_topic_id == thread_id,
                        SupportConversation.status == "OPEN",
                    )
                    .order_by(SupportConversation.created_at.desc())
                    .limit(1)
                )
                if conv_record:
                    conv_id = conv_record.id

            if conv_id is None:
                self._send_safe(
                    support_chat_id,
                    "ℹ️ To close a conversation, send /close inside the customer's forum topic or reply to a customer message with /close.",
                    reply_to_message_id=message_id,
                    message_thread_id=thread_id,
                )
                return

            conv = svc.close_conversation(conv_id, admin_id)
            if conv is None:
                self._send_safe(support_chat_id, "⚠️ Conversation not found.", reply_to_message_id=message_id, message_thread_id=thread_id)
                return

            if conv.closed_at is None and conv.status == "CLOSED":
                self._send_safe(
                    support_chat_id,
                    "ℹ️ This conversation was already closed.",
                    reply_to_message_id=message_id,
                    message_thread_id=thread_id,
                )
                db.rollback()
                return

            topic_id = conv.support_topic_id

            # Rename topic to 🔒 and close it
            if topic_id is not None:
                ctx = svc.get_customer_context(conv.customer_telegram_id)
                closed_name = self._build_topic_name(ctx, closed=True)
                try:
                    self.client.edit_forum_topic(
                        chat_id=support_chat_id,
                        message_thread_id=topic_id,
                        name=closed_name,
                    )
                except SupportApiError as exc:
                    logger.warning("support_topic_rename_failed: topic_id=%s exc=%s", topic_id, exc)
                try:
                    self.client.close_forum_topic(
                        chat_id=support_chat_id,
                        message_thread_id=topic_id,
                    )
                except SupportApiError as exc:
                    logger.warning("support_topic_close_failed: topic_id=%s exc=%s", topic_id, exc)

            self._send_safe(
                support_chat_id,
                "🔒 Support conversation closed.",
                reply_to_message_id=message_id,
                message_thread_id=topic_id,
            )

            customer_id = conv.customer_telegram_id
            try:
                self.client.send_message(
                    chat_id=customer_id,
                    text=(
                        "🔒 Your support conversation has been closed.\n\n"
                        "If you need further assistance, send us a new message."
                    ),
                )
            except SupportApiError as exc:
                logger.info("support_close_customer_notify_failed: customer_id=%s exc=%s", customer_id, exc)

            db.commit()

        except SQLAlchemyError:
            logger.exception("support_close_db_error: admin_id=%s", admin_id)
            db.rollback()
        finally:
            if should_close:
                db.close()

    # ------------------------------------------------------------------
    # Forum Topic helpers
    # ------------------------------------------------------------------

    def _build_topic_name(self, ctx: dict, closed: bool = False) -> str:
        """Build a Forum Topic display name from customer context.

        Format (open):   🟢 @username — #ORDER_ID
                         🟢 @username — New Customer
                         🟢 Customer 1042835341
        Format (closed): 🔒 @username — #ORDER_ID  (same suffix)

        The topic name is cosmetic ONLY.  Customer identity is always
        resolved from the database — never from the topic title.
        Telegram Forum Topic names are capped at 128 characters.
        """
        icon = "🔒" if closed else "🟢"
        if ctx.get("username"):
            label = f"@{ctx['username']}"
        elif ctx.get("first_name"):
            label = str(ctx["first_name"])
        else:
            label = f"Customer {ctx['telegram_id']}"

        suffix = f"#{ctx['recent_order_id']}" if ctx.get("recent_order_id") else "New Customer"
        return f"{icon} {label} — {suffix}"[:128]

    def _create_topic_safe(self, support_chat_id: int, topic_name: str) -> int | None:
        """Create a Forum Topic and return its message_thread_id.

        Returns None on failure (non-forum chat, permissions error, etc.).
        Logs at ERROR level on failure so operators cannot miss the configuration issue.
        Relay continues without topics on failure — no messages are lost.
        """
        logger.debug(
            "support_topic_create_attempt: chat_id=%s name=%r",
            support_chat_id,
            topic_name,
        )
        try:
            result = self.client.create_forum_topic(
                chat_id=support_chat_id,
                name=topic_name,
                icon_color=TOPIC_COLOR_GREEN,
            )
            topic_id: int = result["message_thread_id"]
            logger.info(
                "support_topic_created",
                extra={"fields": {"topic_id": topic_id, "name": topic_name, "chat_id": support_chat_id}},
            )
            return topic_id
        except SupportApiError as exc:
            # ERROR level — this failure means all messages go to General.
            # Common causes: bot is not admin, or can_manage_topics=false.
            logger.error(
                "support_topic_create_failed: chat_id=%s error=%s — "
                "Ensure @SupportBot is an admin in the supergroup with Manage Topics permission. "
                "Messages will appear in General until this is fixed.",
                support_chat_id,
                exc,
            )
            return None

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    def _send_welcome(self, chat_id: int) -> None:
        self._send_safe(
            chat_id,
            "👋 Welcome to SubZone Support\n\n"
            "How can we help you?\n\n"
            "💬 Send your message below and our support team will get back to you.\n\n"
            "⏱️ Our support team will reply as soon as possible.",
        )

    def _build_context_header(
        self,
        ctx: dict,
        conv: SupportConversation,
        is_new: bool,
    ) -> str:
        """Build the context header posted into the Forum Topic after the copied message.

        This message is informational only and is NOT the reply target.
        Admins must press Reply on the COPIED customer message above, not this header.
        """
        username_line = f"@{ctx['username']}" if ctx.get("username") else "(no username)"
        first_name = ctx.get("first_name") or ""
        header_parts = ["─────────────────────────"]
        if is_new:
            header_parts.append("🆕 NEW SUPPORT CONVERSATION")
        else:
            header_parts.append("💬 SUPPORT MESSAGE")

        header_parts += [
            f"👤 Customer: {username_line}",
            f"🆔 Telegram ID: {ctx['telegram_id']}",
        ]
        if first_name:
            header_parts.append(f"📛 Name: {first_name}")

        if ctx.get("recent_order_id"):
            order_ts = ""
            if ctx.get("recent_order_created_at"):
                order_ts = f" ({ctx['recent_order_created_at'].strftime('%Y-%m-%d')})"
            header_parts += [
                f"📦 Recent order: #{ctx['recent_order_id']}{order_ts}",
                f"📋 Status: {ctx['recent_order_status']}",
            ]

        header_parts.append("↩️ Reply to the message above to respond to the customer.")
        return "\n".join(header_parts)

    def _send_safe(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: int | None = None,
        message_thread_id: int | None = None,
    ) -> None:
        """Send a message without raising.  Logs failures."""
        try:
            self.client.send_message(
                chat_id=chat_id,
                text=text,
                reply_to_message_id=reply_to_message_id,
                message_thread_id=message_thread_id,
            )
        except SupportApiError as exc:
            logger.warning("support_send_safe_failed: chat_id=%s exc=%s", chat_id, exc)


# ---------------------------------------------------------------------------
# Polling worker
# ---------------------------------------------------------------------------


class SupportPollingWorker:
    """Async polling loop for the Support Bot.

    Mirrors TelegramPollingWorker in telegram.py.
    Can be run embedded inside FastAPI lifespan (single-container mode)
    or as a standalone worker via support_entrypoint.py.
    """

    def __init__(self, settings: Settings) -> None:
        if not settings.support_bot_token:
            raise SupportApiError("SUPPORT_BOT_TOKEN is not set")
        self.settings = settings
        self.client = SupportTelegramClient(settings.support_bot_token)
        self.bot = SupportBot(settings, self.client)
        self._stop = asyncio.Event()

    async def run(self) -> None:
        offset: int | None = None
        poll_timeout = self.settings.telegram_poll_timeout_seconds
        while not self._stop.is_set():
            try:
                updates = await asyncio.to_thread(
                    self.client.get_updates, offset, poll_timeout
                )
                for update in updates:
                    offset = int(update["update_id"]) + 1
                    try:
                        await asyncio.to_thread(self.bot.handle_update, update)
                    except Exception:
                        logger.exception(
                            "support_update_error: update_id=%s",
                            update.get("update_id"),
                        )
            except SupportApiError as poll_exc:
                # 409 = another instance polls the same token; retrying fast just fights it.
                conflict = "Conflict" in str(poll_exc)
                logger.log(
                    logging.WARNING if conflict else logging.ERROR,
                    "support_polling_failed: exc_type=%s msg=%s",
                    type(poll_exc).__name__,
                    str(poll_exc)[:200],
                    exc_info=not conflict,
                )
                await asyncio.sleep(60 if conflict else 5)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("support_polling_unexpected_error")
                await asyncio.sleep(5)

    async def stop(self) -> None:
        self._stop.set()
