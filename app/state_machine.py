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


class CampaignStatus(StrEnum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    ENDED = "ENDED"
    DRAWING = "DRAWING"
    DRAWN = "DRAWN"
    CANCELLED = "CANCELLED"


CAMPAIGN_ALLOWED_TRANSITIONS: dict[CampaignStatus, set[CampaignStatus]] = {
    CampaignStatus.DRAFT: {CampaignStatus.SCHEDULED, CampaignStatus.ACTIVE, CampaignStatus.CANCELLED},
    CampaignStatus.SCHEDULED: {CampaignStatus.ACTIVE, CampaignStatus.CANCELLED},
    CampaignStatus.ACTIVE: {CampaignStatus.ENDED, CampaignStatus.DRAWING, CampaignStatus.CANCELLED},
    CampaignStatus.ENDED: {CampaignStatus.DRAWING, CampaignStatus.CANCELLED},
    CampaignStatus.DRAWING: {CampaignStatus.DRAWN, CampaignStatus.ENDED},
    CampaignStatus.DRAWN: set(),
    CampaignStatus.CANCELLED: set(),
}


def validate_campaign_transition(current: str, target: CampaignStatus) -> None:
    current_state = CampaignStatus(current)
    if target not in CAMPAIGN_ALLOWED_TRANSITIONS[current_state]:
        raise InvalidTransition(f"Cannot transition campaign {current_state} -> {target}")


class CampaignRuleType(StrEnum):
    ANY_PURCHASE = "ANY_PURCHASE"
    MIN_SPEND = "MIN_SPEND"
    REFERRAL_JOIN = "REFERRAL_JOIN"
    REFERRAL_PURCHASE = "REFERRAL_PURCHASE"


class PrizeType(StrEnum):
    PRODUCT = "PRODUCT"
    CUSTOM = "CUSTOM"


class CampaignEntryStatus(StrEnum):
    ACTIVE = "ACTIVE"
    VOIDED = "VOIDED"
    REVERSED = "REVERSED"


class WinnerClaimStatus(StrEnum):
    PENDING_CLAIM = "PENDING_CLAIM"
    CONTACTED = "CONTACTED"
    CLAIMED = "CLAIMED"
    CANCELLED = "CANCELLED"



# ---------------------------------------------------------------------------
# Provider Funding Architecture -- Phase 1
# ---------------------------------------------------------------------------


class FundingMode(StrEnum):
    """Determines how provider purchases are funded.

    PROVIDER_WALLET: Provider bot pre-holds funds (existing behavior, unchanged).
    BINANCE_JIT: Store owner Binance Pay merchant wallet funds just-in-time.
    """

    PROVIDER_WALLET = 'PROVIDER_WALLET'
    BINANCE_JIT = 'BINANCE_JIT'


BINANCE_JIT_SUPPORTED_SLUGS: frozenset[str] = frozenset({'insightx', 'prodseller'})


class OrderFundingStatus(StrEnum):
    """BINANCE_JIT per-order funding lifecycle (separate from OrderStatus).

    NULL:                  PROVIDER_WALLET mode -- no JIT lifecycle.
    RESERVED:              capacity reserved from Binance pool, TTL 20 min.
    FUNDING_PENDING:       Binance payout initiated; awaiting confirmation.
    FUNDING_UNKNOWN:       Payout outcome uncertain; reconciliation in progress. (Phase 5)
    FUNDING_MANUAL_REVIEW: Automated resolution exhausted; admin action required. (Phase 5)
    FUNDED:                Binance payout confirmed successful.
    SETTLED:               supplier order complete, reservation settled.
    FUNDING_FAILED:        payout definitively failed, reservation released.
    RELEASED:              reservation released without payout.
    """

    RESERVED              = 'RESERVED'
    FUNDING_PENDING       = 'FUNDING_PENDING'
    FUNDING_UNKNOWN       = 'FUNDING_UNKNOWN'        # Phase 5
    FUNDING_MANUAL_REVIEW = 'FUNDING_MANUAL_REVIEW'  # Phase 5
    FUNDED                = 'FUNDED'
    SETTLED               = 'SETTLED'
    FUNDING_FAILED        = 'FUNDING_FAILED'
    RELEASED              = 'RELEASED'


# ---------------------------------------------------------------------------
# Provider Funding Architecture -- Phase 2
# ---------------------------------------------------------------------------


class ReservationStatus(StrEnum):
    """Lifecycle of a JIT financial reservation against the shared Binance USDT pool.

    IMPORTANT -- CONFIRMED meaning
    CONFIRMED does NOT mean the reservation was created/committed to the DB.
    A PENDING reservation is already durably committed to the DB on creation.
    CONFIRMED means: the Binance payout was EXECUTED AND VERIFIED (Phase 6 only).
    No reservation reaches CONFIRMED before Phase 6 is wired.

    IMPORTANT -- Idempotency and re-attempt semantics
    Same checkout retry -> reuse the SAME idempotency_key -> existing reservation returned.
    New financial attempt after RELEASED/EXPIRED -> use a NEW idempotency_key.
    RELEASED and EXPIRED are TERMINAL. They cannot be reactivated.

    PENDING    Created atomically. Counts against pool. TTL 20 min. No Binance call yet.
    CONFIRMED  Binance payout executed and verified (Phase 6). Still counts against pool.
    RELEASED   Does not count against pool. Terminal.
    EXPIRED    TTL elapsed. Does not count against pool. Terminal (accounting uses expires_at).

    Lifecycle transitions:
        PENDING -> CONFIRMED (via confirm_reservation, Phase 6) -> RELEASED
        PENDING -> RELEASED  (via release_reservation)
        PENDING -> EXPIRED   (TTL; accounting excludes; sweep marks status)
    """

    PENDING   = 'PENDING'
    CONFIRMED = 'CONFIRMED'
    RELEASED  = 'RELEASED'
    EXPIRED   = 'EXPIRED'
