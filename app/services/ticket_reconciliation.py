"""app/services/ticket_reconciliation.py

Ticket Accounting Reconciliation Engine (Wallet Economy v2.7 — Phase 2).
Verifies all 7 Phase 2 ticket invariants for CustomerTicketBalance and CustomerTicket:
  1. Available Balance Parity (SUM(delta) == available_tickets)
  2. Total Earned Parity (SUM(delta > 0) == total_earned_tickets)
  3. Total Spent Parity (SUM(|delta < 0|) == total_spent_tickets)
  4. Balance Formula Equality (available == total_earned - total_spent)
  5. Non-Negative Balances (available >= 0, earned >= 0, spent >= 0)
  6. Sequence Contiguity (1..N unbroken, count=N, next_sequence=N+1, zero gaps/duplicates)
  7. Historical Step-by-Step Ledger Chain Continuity
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerTicket, CustomerTicketBalance, OrderTicketRefundSettlement

logger = logging.getLogger(__name__)


@dataclass
class TicketInvariantResult:
    invariant_number: int
    name: str
    passed: bool
    details: str
    expected: Any = None
    actual: Any = None


@dataclass
class TicketReconciliationReport:
    customer_id: int
    is_valid: bool
    checks: list[TicketInvariantResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reconciled_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def add_check(
        self,
        num: int,
        name: str,
        passed: bool,
        details: str,
        expected: Any = None,
        actual: Any = None,
    ) -> None:
        check = TicketInvariantResult(
            invariant_number=num,
            name=name,
            passed=passed,
            details=details,
            expected=expected,
            actual=actual,
        )
        self.checks.append(check)
        if not passed:
            self.is_valid = False
            self.errors.append(f"Invariant {num} ({name}) FAILED: {details}")


class TicketReconciliationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def reconcile_customer(self, customer_id: int) -> TicketReconciliationReport:
        """Run all 7 Phase 2 ticket invariants against the specified customer."""
        balance = self.db.get(CustomerTicketBalance, customer_id)
        if balance is None:
            report = TicketReconciliationReport(
                customer_id=customer_id,
                is_valid=False,
            )
            report.errors.append(f"CustomerTicketBalance for customer {customer_id} not found.")
            return report

        report = TicketReconciliationReport(
            customer_id=customer_id,
            is_valid=True,
        )

        # Fetch all ticket ledger transactions ordered by sequence
        tickets = list(
            self.db.execute(
                select(CustomerTicket)
                .where(CustomerTicket.customer_id == customer_id)
                .order_by(CustomerTicket.ticket_sequence.asc())
            ).scalars().all()
        )

        # -------------------------------------------------------------------
        # Invariant 1: Available Balance Parity (SUM Validation)
        # -------------------------------------------------------------------
        sum_delta = sum(t.delta for t in tickets)
        p1 = balance.available_tickets == sum_delta
        report.add_check(
            num=1,
            name="Available Balance Parity",
            passed=p1,
            details=f"available_tickets={balance.available_tickets}, SUM(delta)={sum_delta}",
            expected=balance.available_tickets,
            actual=sum_delta,
        )

        # -------------------------------------------------------------------
        # Invariant 2: Total Earned Parity (SUM Validation)
        # -------------------------------------------------------------------
        sum_earned = sum(t.delta for t in tickets if t.delta > 0)
        p2 = balance.total_earned_tickets == sum_earned
        report.add_check(
            num=2,
            name="Total Earned Parity",
            passed=p2,
            details=f"total_earned_tickets={balance.total_earned_tickets}, SUM(delta > 0)={sum_earned}",
            expected=balance.total_earned_tickets,
            actual=sum_earned,
        )

        # -------------------------------------------------------------------
        # Invariant 3: Total Spent Parity (SUM Validation)
        # -------------------------------------------------------------------
        sum_spent = sum(-t.delta for t in tickets if t.delta < 0)
        p3 = balance.total_spent_tickets == sum_spent
        report.add_check(
            num=3,
            name="Total Spent Parity",
            passed=p3,
            details=f"total_spent_tickets={balance.total_spent_tickets}, SUM(|delta < 0|)={sum_spent}",
            expected=balance.total_spent_tickets,
            actual=sum_spent,
        )

        # -------------------------------------------------------------------
        # Invariant 4: Balance Formula Equality
        # -------------------------------------------------------------------
        expected_available = balance.total_earned_tickets - balance.total_spent_tickets
        p4 = balance.available_tickets == expected_available
        report.add_check(
            num=4,
            name="Balance Formula Equality",
            passed=p4,
            details=f"available={balance.available_tickets}, earned-spent={expected_available}",
            expected=expected_available,
            actual=balance.available_tickets,
        )

        # -------------------------------------------------------------------
        # Invariant 5: Non-Negative Balances
        # -------------------------------------------------------------------
        p5 = (
            balance.available_tickets >= 0
            and balance.total_earned_tickets >= 0
            and balance.total_spent_tickets >= 0
        )
        report.add_check(
            num=5,
            name="Non-Negative Balances",
            passed=p5,
            details=(
                f"available={balance.available_tickets} >= 0, "
                f"earned={balance.total_earned_tickets} >= 0, "
                f"spent={balance.total_spent_tickets} >= 0"
            ),
            expected="all non-negative",
            actual="all non-negative" if p5 else "contains negative",
        )

        # -------------------------------------------------------------------
        # Invariant 6: Sequence Contiguity (1..N unbroken, zero gaps/duplicates)
        # -------------------------------------------------------------------
        sequences = [t.ticket_sequence for t in tickets]
        expected_sequences = list(range(1, len(tickets) + 1))
        expected_next = len(tickets) + 1
        p6 = (sequences == expected_sequences) and (balance.next_sequence == expected_next)
        report.add_check(
            num=6,
            name="Sequence Contiguity",
            passed=p6,
            details=(
                f"Sequences 1..{len(tickets)} unbroken: {sequences == expected_sequences}. "
                f"next_sequence={balance.next_sequence} (expected {expected_next})"
            ),
            expected=expected_sequences,
            actual=sequences,
        )

        # -------------------------------------------------------------------
        # Invariant 7: Historical Step-by-Step Ledger Chain Continuity
        # -------------------------------------------------------------------
        running_calc = 0
        p7 = True
        p7_failure_details = ""

        for idx, t in enumerate(tickets, start=1):
            running_calc += t.delta
            if t.balance_after != running_calc:
                p7 = False
                p7_failure_details = (
                    f"Step {idx} (tx_id={t.id}): delta={t.delta}, "
                    f"recorded balance_after={t.balance_after}, computed={running_calc}"
                )
                break

            if t.balance_after < 0:
                p7 = False
                p7_failure_details = (
                    f"Step {idx} (tx_id={t.id}): balance_after negative: {t.balance_after}"
                )
                break

        if p7 and tickets:
            if running_calc != balance.available_tickets:
                p7 = False
                p7_failure_details = (
                    f"Final computed running balance {running_calc} does not match "
                    f"materialized balance {balance.available_tickets}"
                )

        report.add_check(
            num=7,
            name="Chain Continuity",
            passed=p7,
            details="All historical transitions valid" if p7 else p7_failure_details,
            expected="Valid monotonic chain",
            actual="Valid" if p7 else "Broken",
        )

        # -------------------------------------------------------------------
        # Invariant 8 (Phase 6): Independent FIFO Source Lot Conservation
        # -------------------------------------------------------------------
        # Replays history independently without sharing the production refund helper.
        p8 = True
        p8_details = ""
        recon_lots: list[dict] = []
        recon_index: dict[tuple[str, str], dict] = {}
        recognized_pos = {
            "ORDER_PURCHASE",
            "ORDER_REWARD",
            "REWARD",
            "REFERRAL_FULFILLED",
            "PROMOTIONAL_GRANT",
            "ADMIN_GRANT",
        }

        for t in tickets:
            if t.delta > 0:
                if t.source_type not in recognized_pos:
                    p8 = False
                    p8_details = f"FAIL-CLOSED: Unrecognized positive source_type={t.source_type} at sequence {t.ticket_sequence}"
                    break
                lot = {
                    "source_type": t.source_type,
                    "source_id": t.source_id,
                    "seq": t.ticket_sequence,
                    "earned": t.delta,
                    "burned": 0,
                    "clawed_back": 0,
                    "remaining": t.delta,
                }
                recon_lots.append(lot)
                recon_index[(t.source_type, t.source_id)] = lot
            elif t.delta < 0:
                if t.source_type == "LUCK_EVENT_BURN":
                    burn_needed = abs(t.delta)
                    for lot in recon_lots:
                        if lot["remaining"] > 0:
                            consumed = min(burn_needed, lot["remaining"])
                            lot["burned"] += consumed
                            lot["remaining"] -= consumed
                            burn_needed -= consumed
                            if burn_needed == 0:
                                break
                    if burn_needed > 0:
                        p8 = False
                        p8_details = f"Solvency breach during replay at sequence {t.ticket_sequence}"
                        break
                elif t.source_type == "ORDER_REFUND_CLAWBACK":
                    target_key = ("ORDER_PURCHASE", t.source_id)
                    target_lot = recon_index.get(target_key)
                    if target_lot is None:
                        p8 = False
                        p8_details = f"Target order lot {t.source_id} not found for clawback at sequence {t.ticket_sequence}"
                        break
                    clawback_amt = abs(t.delta)
                    if clawback_amt > target_lot["remaining"]:
                        p8 = False
                        p8_details = f"Clawback {clawback_amt} exceeds remaining {target_lot['remaining']} at sequence {t.ticket_sequence}"
                        break
                    target_lot["clawed_back"] += clawback_amt
                    target_lot["remaining"] -= clawback_amt
                else:
                    p8 = False
                    p8_details = f"FAIL-CLOSED: Unrecognized negative source_type={t.source_type} at sequence {t.ticket_sequence}"
                    break

        if p8:
            total_lot_remaining = sum(lot["remaining"] for lot in recon_lots)
            if total_lot_remaining != balance.available_tickets:
                p8 = False
                p8_details = f"FIFO lot remaining sum ({total_lot_remaining}) != available_tickets ({balance.available_tickets})"
            else:
                p8_details = f"All {len(recon_lots)} source lots reconcile to available_tickets={balance.available_tickets}"

        report.add_check(
            num=8,
            name="FIFO Source Lot Conservation",
            passed=p8,
            details=p8_details,
            expected=balance.available_tickets,
            actual=sum(lot["remaining"] for lot in recon_lots) if p8 else "Reconciliation Failed",
        )

        # -------------------------------------------------------------------
        # Invariant 9 (Phase 6): Refund Settlement Parity
        # -------------------------------------------------------------------
        settlements = list(
            self.db.execute(
                select(OrderTicketRefundSettlement)
                .where(OrderTicketRefundSettlement.customer_id == customer_id)
            ).scalars().all()
        )
        p9 = True
        p9_details = ""
        total_settlement_clawbacks = sum(s.clawback_tickets for s in settlements)
        total_ledger_clawbacks = sum(
            abs(t.delta) for t in tickets if t.source_type == "ORDER_REFUND_CLAWBACK" and t.delta < 0
        )

        for s in settlements:
            if s.clawback_tickets + s.unrecovered_tickets != s.original_earned_tickets:
                p9 = False
                p9_details = (
                    f"Settlement parity breach for order {s.order_id}: "
                    f"clawback({s.clawback_tickets}) + unrecovered({s.unrecovered_tickets}) != original({s.original_earned_tickets})"
                )
                break

        if p9:
            if total_settlement_clawbacks != total_ledger_clawbacks:
                p9 = False
                p9_details = (
                    f"Total settlement clawbacks ({total_settlement_clawbacks}) != "
                    f"total ledger clawbacks ({total_ledger_clawbacks})"
                )
            else:
                p9_details = (
                    f"{len(settlements)} settlements verified; total clawbacks={total_settlement_clawbacks} match ledger"
                )

        report.add_check(
            num=9,
            name="Refund Settlement Parity",
            passed=p9,
            details=p9_details,
            expected=total_ledger_clawbacks,
            actual=total_settlement_clawbacks,
        )

        # -------------------------------------------------------------------
        # Invariant 10 (Phase 6): Refund Source Attribution
        # -------------------------------------------------------------------
        p10 = True
        p10_details = ""
        order_earnings = {
            t.source_id: t.delta for t in tickets if t.source_type == "ORDER_PURCHASE" and t.delta > 0
        }

        for t in tickets:
            if t.source_type == "ORDER_REFUND_CLAWBACK":
                orig = order_earnings.get(t.source_id, 0)
                if abs(t.delta) > orig:
                    p10 = False
                    p10_details = (
                        f"Clawback for order {t.source_id} ({abs(t.delta)}) exceeds "
                        f"original earned tickets ({orig})"
                    )
                    break

        if p10:
            p10_details = "All refund clawbacks are strictly bounded by original order earnings"

        report.add_check(
            num=10,
            name="Refund Source Attribution",
            passed=p10,
            details=p10_details,
            expected="All clawbacks <= original order earnings",
            actual="Verified" if p10 else "Attribution Breach",
        )

        return report

    def reconcile_all(self) -> list[TicketReconciliationReport]:
        """Reconcile ticket balances for all customers in the database."""
        customer_ids = self.db.execute(
            select(CustomerTicketBalance.customer_id).order_by(CustomerTicketBalance.customer_id.asc())
        ).scalars().all()
        return [self.reconcile_customer(cid) for cid in customer_ids]
