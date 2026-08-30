from __future__ import annotations

from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAYMENT_CREATED = "PAYMENT_CREATED"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAYMENT_CONFIRMED = "PAYMENT_CONFIRMED"
    FULFILLMENT_PENDING = "FULFILLMENT_PENDING"
    FULFILLMENT_PROCESSING = "FULFILLMENT_PROCESSING"
    FULFILLMENT_REVIEW = "FULFILLMENT_REVIEW"
    FULFILLED = "FULFILLED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    REFUNDED = "REFUNDED"


ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.PAYMENT_CREATED, OrderStatus.CANCELLED},
    OrderStatus.PAYMENT_CREATED: {OrderStatus.PAYMENT_PENDING, OrderStatus.PAYMENT_CONFIRMED, OrderStatus.FAILED, OrderStatus.CANCELLED},
    OrderStatus.PAYMENT_PENDING: {OrderStatus.PAYMENT_CONFIRMED, OrderStatus.FAILED, OrderStatus.CANCELLED},
    OrderStatus.PAYMENT_CONFIRMED: {OrderStatus.FULFILLMENT_PENDING},
    OrderStatus.FULFILLMENT_PENDING: {OrderStatus.FULFILLMENT_PROCESSING, OrderStatus.FULFILLMENT_REVIEW, OrderStatus.FAILED},
    OrderStatus.FULFILLMENT_PROCESSING: {OrderStatus.FULFILLED, OrderStatus.FULFILLMENT_PENDING, OrderStatus.FULFILLMENT_REVIEW, OrderStatus.FAILED},
    OrderStatus.FULFILLMENT_REVIEW: {OrderStatus.FULFILLMENT_PENDING, OrderStatus.CANCELLED},
    OrderStatus.FULFILLED: {OrderStatus.REFUND_PENDING},
    OrderStatus.FAILED: {OrderStatus.FULFILLMENT_PENDING, OrderStatus.REFUND_PENDING, OrderStatus.CANCELLED},
    OrderStatus.CANCELLED: {OrderStatus.REFUND_PENDING, OrderStatus.REFUNDED},
    OrderStatus.REFUND_PENDING: {OrderStatus.REFUNDED, OrderStatus.FAILED},
    OrderStatus.REFUNDED: set(),
}


class InvalidTransition(ValueError):
    pass


def validate_transition(current: str, target: OrderStatus) -> None:
    current_state = OrderStatus(current)
    if target not in ALLOWED_TRANSITIONS[current_state]:
        raise InvalidTransition(f"Cannot transition {current_state} -> {target}")


class GiveawayStatus(StrEnum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    ENDED = "ENDED"
    CANCELLED = "CANCELLED"


GIVEAWAY_ALLOWED_TRANSITIONS: dict[GiveawayStatus, set[GiveawayStatus]] = {
    GiveawayStatus.DRAFT: {GiveawayStatus.SCHEDULED, GiveawayStatus.ACTIVE, GiveawayStatus.CANCELLED},
    GiveawayStatus.SCHEDULED: {GiveawayStatus.ACTIVE, GiveawayStatus.CANCELLED},
    GiveawayStatus.ACTIVE: {GiveawayStatus.PAUSED, GiveawayStatus.ENDED, GiveawayStatus.CANCELLED},
    GiveawayStatus.PAUSED: {GiveawayStatus.ACTIVE, GiveawayStatus.CANCELLED},
    GiveawayStatus.ENDED: set(),
    GiveawayStatus.CANCELLED: set(),
}


def validate_giveaway_transition(current: str, target: GiveawayStatus) -> None:
    current_state = GiveawayStatus(current)
    if target not in GIVEAWAY_ALLOWED_TRANSITIONS[current_state]:
        raise InvalidTransition(f"Cannot transition giveaway {current_state} -> {target}")

