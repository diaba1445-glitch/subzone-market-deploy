from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import NotificationDelivery, Order


class MessageSender(Protocol):
    def send_message(self, telegram_user_id: int, text: str) -> None: ...


class NotificationService:
    def __init__(self, db: Session, sender: MessageSender | None = None) -> None:
        self.db = db
        self.sender = sender

    def notify(self, order: Order, notification_type: str, text: str) -> bool:
        recipient = str(order.user.telegram_user_id)
        delivery = self.db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.order_id == order.id,
                NotificationDelivery.notification_type == notification_type,
                NotificationDelivery.channel == "telegram",
                NotificationDelivery.recipient == recipient,
            )
        )
        if delivery and delivery.status == "SENT":
            return False
        if delivery is None:
            delivery = NotificationDelivery(
                order_id=order.id,
                notification_type=notification_type,
                channel="telegram",
                recipient=recipient,
                status="PENDING",
            )
            self.db.add(delivery)
            try:
                self.db.flush()
            except IntegrityError:
                self.db.rollback()
                delivery = self.db.scalar(
                    select(NotificationDelivery).where(
                        NotificationDelivery.order_id == order.id,
                        NotificationDelivery.notification_type == notification_type,
                        NotificationDelivery.channel == "telegram",
                        NotificationDelivery.recipient == recipient,
                    )
                )
        if delivery is None or self.sender is None:
            self.db.commit()
            return False
        delivery.attempts += 1
        try:
            self.sender.send_message(order.user.telegram_user_id, text)
        except Exception as exc:  # Telegram failures must not change financial state.
            delivery.status = "FAILED"
            delivery.last_error = str(exc)[:1000]
            self.db.commit()
            return False
        delivery.status = "SENT"
        delivery.sent_at = datetime.now(UTC)
        self.db.commit()
        return True

    def notify_deposit(
        self,
        telegram_user_id: int,
        idempotency_key: str,
        notification_type: str,
        text: str,
    ) -> bool:
        """Send a deposit lifecycle notification with idempotency via NotificationDelivery.

        Uses the unique idempotency_key constraint on NotificationDelivery so that
        repeated calls for the same deposit event (webhook retry, polling race, restart)
        never deliver a duplicate message to the customer.

        Idempotency key format: 'deposit:{internal_deposit_id}:{EVENT_TYPE}'
        e.g. 'deposit:DEP-AABBCC:COMPLETED' or 'deposit:DEP-AABBCC:FAILED'.

        If self.sender is None, records a PENDING delivery row and returns False.
        Telegram delivery failure does NOT raise -- records error and returns False.
        The caller's financial state is never affected.
        """
        recipient = str(telegram_user_id)

        # Check for an already-sent notification via the idempotency_key unique column.
        existing = self.db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == idempotency_key,
            )
        )
        if existing is not None and existing.status == "SENT":
            return False

        if existing is None:
            delivery = NotificationDelivery(
                order_id=None,
                notification_type=notification_type,
                channel="telegram",
                recipient=recipient,
                status="PENDING",
                idempotency_key=idempotency_key,
                # Store the text in payload so the retry worker can re-send it.
                payload={"text": text},
            )
            self.db.add(delivery)
            try:
                self.db.flush()
            except IntegrityError:
                # Race: another process already inserted this key -- reload and check.
                self.db.rollback()
                existing = self.db.scalar(
                    select(NotificationDelivery).where(
                        NotificationDelivery.idempotency_key == idempotency_key,
                    )
                )
                if existing is not None and existing.status == "SENT":
                    return False
                delivery = existing
        else:
            delivery = existing

        if delivery is None or self.sender is None:
            return False

        delivery.attempts += 1
        try:
            self.sender.send_message(telegram_user_id, text)
        except Exception as exc:  # Telegram failures must never affect financial state.
            delivery.status = "FAILED"
            delivery.last_error = str(exc)[:1000]
            return False
        delivery.status = "SENT"
        delivery.sent_at = datetime.now(UTC)
        return True

