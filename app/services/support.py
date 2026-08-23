from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Order, SupportConversation, SupportMessage, User

logger = logging.getLogger(__name__)


class SupportService:
    """Pure database logic for the support relay.

    No Telegram API calls happen here.  All relay I/O is handled in
    app/support_bot.py.  This service is responsible only for conversation
    and message persistence.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------

    def get_open_conversation(self, customer_telegram_id: int) -> SupportConversation | None:
        """Return the current OPEN conversation for the customer, or None."""
        return self.db.scalar(
            select(SupportConversation)
            .where(
                SupportConversation.customer_telegram_id == customer_telegram_id,
                SupportConversation.status == "OPEN",
            )
            .order_by(SupportConversation.created_at.desc())
            .limit(1)
        )

    def get_or_create_conversation(self, customer_telegram_id: int) -> tuple[SupportConversation, bool]:
        """Return (conversation, created).

        Returns the existing OPEN conversation if one exists, otherwise creates
        a new one.  A message after closure always creates a new conversation
        because closed conversations are not reopened.
        """
        existing = self.get_open_conversation(customer_telegram_id)
        if existing:
            return existing, False
        conv = SupportConversation(
            customer_telegram_id=customer_telegram_id,
            status="OPEN",
        )
        self.db.add(conv)
        self.db.flush()
        logger.info(
            "support_conversation_created",
            extra={"fields": {"conversation_id": conv.id, "customer_telegram_id": customer_telegram_id}},
        )
        return conv, True

    def close_conversation(self, conversation_id: int, admin_telegram_id: int) -> SupportConversation | None:
        """Close the conversation.  Returns the conversation or None if not found/already closed."""
        conv = self.db.get(SupportConversation, conversation_id)
        if not conv:
            logger.warning("support_close_not_found: conversation_id=%s", conversation_id)
            return None
        if conv.status == "CLOSED":
            return conv  # idempotent
        conv.status = "CLOSED"
        conv.closed_at = datetime.now(UTC)
        self.db.flush()
        logger.info(
            "support_conversation_closed",
            extra={
                "fields": {
                    "conversation_id": conversation_id,
                    "admin_telegram_id": admin_telegram_id,
                }
            },
        )
        return conv

    def close_open_conversation(self, customer_telegram_id: int, admin_telegram_id: int) -> SupportConversation | None:
        """Close the customer's current OPEN conversation.

        Called by the /close command handler when it resolves the conversation
        from a support message rather than a conversation ID.
        """
        conv = self.get_open_conversation(customer_telegram_id)
        if not conv:
            return None
        return self.close_conversation(conv.id, admin_telegram_id)

    def set_topic_id(self, conversation_id: int, topic_id: int) -> None:
        """Persist the Telegram Forum Topic ID for a conversation.

        Called immediately after create_forum_topic succeeds.
        Idempotent: safe to call again with the same topic_id.
        """
        conv = self.db.get(SupportConversation, conversation_id)
        if conv:
            conv.support_topic_id = topic_id
            self.db.flush()
            logger.info(
                "support_topic_id_set",
                extra={"fields": {"conversation_id": conversation_id, "topic_id": topic_id}},
            )


    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    def record_inbound_message(
        self,
        conversation_id: int,
        customer_telegram_id: int,
        customer_message_id: int | None,
        support_chat_id: int,
        support_message_id: int,
    ) -> SupportMessage | None:
        """Persist an INBOUND relay record (customer -> support chat).

        Returns None if the (support_chat_id, support_message_id) pair already
        exists — duplicate Telegram update guard.
        """
        msg = SupportMessage(
            conversation_id=conversation_id,
            customer_telegram_id=customer_telegram_id,
            customer_message_id=customer_message_id,
            support_chat_id=support_chat_id,
            support_message_id=support_message_id,
            direction="INBOUND",
        )
        self.db.add(msg)
        try:
            self.db.flush()
        except IntegrityError as ie:
            # DIAGNOSTIC: log constraint violation details for PostgreSQL pgcode visibility.
            pgcode = getattr(getattr(ie, "orig", None), "pgcode", None)
            logger.info(
                "support_inbound_duplicate_skipped: pgcode=%s support_chat_id=%s support_message_id=%s",
                pgcode,
                support_chat_id,
                support_message_id,
            )
            self.db.rollback()
            return None
        return msg


    def record_outbound_message(
        self,
        conversation_id: int,
        customer_telegram_id: int,
        support_chat_id: int,
        support_message_id: int,
    ) -> SupportMessage | None:
        """Persist an OUTBOUND relay record (support chat -> customer).

        For outbound (admin reply) messages the support_message_id is the
        admin's original message_id in the support chat.  This record is
        not used for routing but provides a full audit trail.

        Returns None on duplicate (idempotent).
        """
        msg = SupportMessage(
            conversation_id=conversation_id,
            customer_telegram_id=customer_telegram_id,
            customer_message_id=None,
            support_chat_id=support_chat_id,
            support_message_id=support_message_id,
            direction="OUTBOUND",
        )
        self.db.add(msg)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            logger.info(
                "support_outbound_duplicate_skipped",
                extra={
                    "fields": {
                        "support_chat_id": support_chat_id,
                        "support_message_id": support_message_id,
                    }
                },
            )
            return None
        return msg

    def get_mapping_by_support_message(
        self,
        support_chat_id: int,
        support_message_id: int,
    ) -> SupportMessage | None:
        """Look up the relay mapping for a support chat message ID.

        This is the core lookup used when an admin presses Reply.
        Returns only INBOUND records because those are the ones the admin
        replies to (admins reply to the copied customer message, not to
        outbound admin messages).
        """
        return self.db.scalar(
            select(SupportMessage)
            .where(
                SupportMessage.support_chat_id == support_chat_id,
                SupportMessage.support_message_id == support_message_id,
                SupportMessage.direction == "INBOUND",
            )
            .limit(1)
        )

    def get_conversation_by_support_message(
        self,
        support_chat_id: int,
        support_message_id: int,
    ) -> SupportConversation | None:
        """Resolve the SupportConversation from a support chat message ID."""
        mapping = self.get_mapping_by_support_message(support_chat_id, support_message_id)
        if not mapping:
            return None
        return self.db.get(SupportConversation, mapping.conversation_id)

    # ------------------------------------------------------------------
    # Customer context (lightweight)
    # ------------------------------------------------------------------

    def get_customer_context(self, customer_telegram_id: int) -> dict:
        """Return minimal customer context for the support chat header.

        Single query for User + one query for most recent order.
        Does not fetch order history.  Does not expose payment credentials
        or internal financial details.
        """
        user: User | None = self.db.scalar(
            select(User).where(User.telegram_user_id == customer_telegram_id).limit(1)
        )
        order: Order | None = self.db.scalar(
            select(Order)
            .join(User, Order.user_id == User.id)
            .where(User.telegram_user_id == customer_telegram_id)
            .order_by(Order.created_at.desc())
            .limit(1)
        )
        ctx: dict = {
            "telegram_id": customer_telegram_id,
            "username": user.username if user else None,
            "first_name": user.first_name if user else None,
        }
        if order:
            ctx["recent_order_id"] = order.internal_order_id
            ctx["recent_order_status"] = order.status
            ctx["recent_order_created_at"] = order.created_at
        return ctx
