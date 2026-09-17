"""app/services/order_ticket_refund_service.py

Order Ticket Refund Settlement & FIFO Provenance Engine (Wallet Economy v2.7 — Phase 6).

Responsibilities:
  1. Reconstruct exact source-level FIFO ticket lots from the immutable CustomerTicket ledger.
  2. Fail-closed on any unrecognized ticket mutation source_type or invalid delta direction.
  3. Execute source-specific order refund clawbacks preserving:
       - Settlement idempotency (OrderTicketRefundSettlement PK)
       - Zero-clawback durability
       - Partial-clawback finality
       - Unrelated-ticket immunity (Referral, other orders)
       - Strict ascending lock hierarchy (Rank 5 Order -> Rank 8 CustomerTicketBalance)
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import CustomerTicket, CustomerTicketBalance, Order, OrderTicketRefundSettlement
from .ticket_service import TicketService

logger = logging.getLogger(__name__)

# Recognized Accounting Mutation Classes
CLASS_1_POSITIVE_EARNINGS = {
    "ORDER_PURCHASE",
    "ORDER_REWARD",
    "REWARD",
    "REFERRAL_FULFILLED",
    "PROMOTIONAL_GRANT",
    "ADMIN_GRANT",
}
CLASS_2_GAMEPLAY_BURNS = {
    "LUCK_EVENT_BURN",
}
CLASS_3_TARGETED_CLAWBACKS = {
    "ORDER_REFUND_CLAWBACK",
}


class ProvenanceReplayError(Exception):
    """Raised when FIFO provenance replay fails or encounters unrecognized mutations."""


class OrderRefundSettlementError(Exception):
    """Raised when an order refund settlement fails invariant verification."""


@dataclass
class TicketLot:
    source_type: str
    source_id: str
    seq: int
    earned: int
    burned: int = 0
    clawed_back: int = 0
    remaining: int = 0

    def __post_init__(self) -> None:
        if self.remaining == 0 and self.earned > 0 and self.burned == 0 and self.clawed_back == 0:
            self.remaining = self.earned


def reconstruct_fifo_lots(
    tickets: list[CustomerTicket],
) -> tuple[list[TicketLot], dict[tuple[str, str], TicketLot]]:
    """Deterministically replay the immutable customer ticket ledger to derive source-level lots.

    Fails closed if any unrecognized ticket mutation type or invalid delta direction appears.
    """
    active_lots: list[TicketLot] = []
    lot_index: dict[tuple[str, str], TicketLot] = {}

    for t in tickets:
        if t.delta > 0:
            # Class 1: Positive Earning Mutations
            if t.source_type not in CLASS_1_POSITIVE_EARNINGS:
                raise ProvenanceReplayError(
                    f"FAIL-CLOSED: Unrecognized positive earning source_type={t.source_type!r} (delta={t.delta})"
                )
            lot = TicketLot(
                source_type=t.source_type,
                source_id=t.source_id,
                seq=t.ticket_sequence,
                earned=t.delta,
                burned=0,
                clawed_back=0,
                remaining=t.delta,
            )
            active_lots.append(lot)
            lot_index[(t.source_type, t.source_id)] = lot

        elif t.delta < 0:
            if t.source_type in CLASS_2_GAMEPLAY_BURNS:
                # Class 2: General Gameplay Burn (FIFO consumption from oldest lots)
                burn_needed = abs(t.delta)
                for lot in active_lots:
                    if lot.remaining > 0:
                        consumed = min(burn_needed, lot.remaining)
                        lot.burned += consumed
                        lot.remaining -= consumed
                        burn_needed -= consumed
                        if burn_needed == 0:
                            break
                if burn_needed > 0:
                    raise ProvenanceReplayError(
                        f"Solvency invariant violated during replay: sequence {t.ticket_sequence} required {abs(t.delta)} but {burn_needed} unsatisfied"
                    )

            elif t.source_type in CLASS_3_TARGETED_CLAWBACKS:
                # Class 3: Targeted Order Refund Clawback (strictly debits referenced order lot)
                target_key = ("ORDER_PURCHASE", t.source_id)
                target_lot = lot_index.get(target_key)
                if target_lot is None:
                    raise ProvenanceReplayError(
                        f"Target order lot {t.source_id} not found for clawback at sequence {t.ticket_sequence}"
                    )
                clawback_amt = abs(t.delta)
                if clawback_amt > target_lot.remaining:
                    raise ProvenanceReplayError(
                        f"Clawback {clawback_amt} exceeds unconsumed balance {target_lot.remaining} for lot {t.source_id} at sequence {t.ticket_sequence}"
                    )
                target_lot.clawed_back += clawback_amt
                target_lot.remaining -= clawback_amt

            else:
                # Class 4: Unrecognized Negative Mutation -> FAIL CLOSED
                raise ProvenanceReplayError(
                    f"FAIL-CLOSED: Unrecognized negative ticket mutation source_type={t.source_type!r} (delta={t.delta})"
                )
        else:
            # delta == 0 is prohibited by DB constraint
            raise ProvenanceReplayError(f"Prohibited zero-delta mutation at sequence {t.ticket_sequence}")

    return active_lots, lot_index


class OrderTicketRefundService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.ticket_service = TicketService(db)

    def reconstruct_fifo_lots(
        self, customer_id: int
    ) -> tuple[list[TicketLot], dict[tuple[str, str], TicketLot]]:
        """Deterministically replay the immutable customer ticket ledger to derive source-level lots."""
        tickets = list(
            self.db.execute(
                select(CustomerTicket)
                .where(CustomerTicket.customer_id == customer_id)
                .order_by(CustomerTicket.ticket_sequence.asc())
            ).scalars().all()
        )
        return reconstruct_fifo_lots(tickets)

    def calculate_unconsumed_order_tickets(self, customer_id: int, order_id: int) -> int:
        """Calculate the exact remaining unconsumed tickets originating from a specific order."""
        _, lot_index = self.reconstruct_fifo_lots(customer_id)
        target_lot = lot_index.get(("ORDER_PURCHASE", str(order_id)))
        if target_lot is None:
            return 0
        return target_lot.remaining

    def get_settlement(self, order_id: int) -> OrderTicketRefundSettlement | None:
        """Retrieve existing refund settlement record by order_id."""
        return self.db.get(OrderTicketRefundSettlement, order_id)

    def process_order_refund_clawback(
        self, order_id: int, caller_owns_commit: bool = True
    ) -> OrderTicketRefundSettlement:
        """Execute source-specific order ticket refund settlement with authoritative multi-rank locking.

        Lock Sequence:
          1. Rank 5 Order row lock (FOR UPDATE)
          2. Check existing settlement (idempotent replay)
          3. Rank 8 CustomerTicketBalance row lock (FOR UPDATE on customer_id)
          4. Re-check existing settlement under lock
          5. Replay FIFO provenance to compute unconsumed order tickets
          6. Persist OrderTicketRefundSettlement inside nested savepoint (catching PK conflict)
          7. Mutate CustomerTicket if clawback_tickets > 0
        """
        # Step 1: Acquire Rank 5 row lock on Order
        order = self.db.execute(
            select(Order).where(Order.id == order_id).with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise OrderRefundSettlementError(f"Order {order_id} not found.")

        # Step 2: Idempotent replay check before acquiring ticket lock
        existing = self.get_settlement(order_id)
        if existing is not None:
            return existing

        # Step 3: Acquire Rank 8 row lock on CustomerTicketBalance
        balance = self.ticket_service.get_balance_for_update(order.user_id)

        # Step 4: Re-check existing settlement under lock
        existing = self.get_settlement(order_id)
        if existing is not None:
            return existing

        # Step 5: Check original earned tickets for this order
        original_ticket = self.db.scalar(
            select(CustomerTicket).where(
                CustomerTicket.source_type == "ORDER_PURCHASE",
                CustomerTicket.source_id == str(order.id),
            )
        )
        if original_ticket is None:
            # Order never earned tickets (e.g. zero-amount giveaway or promo order)
            original_earned = 0
            unconsumed = 0
        else:
            original_earned = original_ticket.delta
            unconsumed = self.calculate_unconsumed_order_tickets(order.user_id, order.id)

        available = balance.available_tickets
        clawback_tickets = min(available, unconsumed)
        unrecovered_tickets = original_earned - clawback_tickets

        # Step 6: Insert OrderTicketRefundSettlement inside nested savepoint
        try:
            with self.db.begin_nested():
                settlement = OrderTicketRefundSettlement(
                    order_id=order.id,
                    customer_id=order.user_id,
                    original_earned_tickets=original_earned,
                    clawback_tickets=clawback_tickets,
                    unrecovered_tickets=unrecovered_tickets,
                    status="SETTLED",
                )
                self.db.add(settlement)
                self.db.flush()
        except IntegrityError:
            # Catch strictly the expected PK conflict on order_ticket_refund_settlements
            existing = self.get_settlement(order.id)
            if existing is not None:
                return existing
            # Unrelated integrity error -> re-raise
            raise

        # Step 7: Debit CustomerTicket if clawback > 0
        if clawback_tickets > 0:
            self.ticket_service.spend_tickets(
                customer_id=order.user_id,
                amount=clawback_tickets,
                source_type="ORDER_REFUND_CLAWBACK",
                source_id=str(order.id),
                description=f"Clawback for refunded order #{order.internal_order_id}",
            )

        if not caller_owns_commit:
            self.db.commit()

        return settlement
