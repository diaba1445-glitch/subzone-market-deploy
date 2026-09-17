"""app/services/luck_reconciliation.py

Luck Event Financial & Ledger Reconciliation Engine (Wallet Economy v2.7 — Phase 3).
Verifies all 5 Phase 3 invariants for LuckEvent and LuckEventAttempt:
  1. Aggregate Winners Count Parity (event.winners_count == COUNT(is_win = TRUE))
  2. Aggregate Distributed Budget Parity (event.distributed_budget == SUM(prize_credited))
  3. Per-Attempt Ticket Parity (CustomerTicket matches ticket_id, attempt_id, customer_id, delta)
  4. Per-Attempt Winning Wallet Parity (WalletTransaction matches wallet_tx_id, attempt_id, wallet, currency, delta)
  5. Per-Attempt Losing Wallet Parity (wallet_tx_id IS NULL, prize_credited == 0, zero wallet txs)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    CustomerTicket,
    LuckEvent,
    LuckEventAttempt,
    WalletTransaction,
)

logger = logging.getLogger(__name__)


@dataclass
class LuckInvariantResult:
    invariant_number: int
    name: str
    passed: bool
    details: str
    expected: Any = None
    actual: Any = None


@dataclass
class LuckEventReconciliationReport:
    event_id: int
    is_valid: bool
    total_attempts: int = 0
    winning_attempts: int = 0
    losing_attempts: int = 0
    checks: list[LuckInvariantResult] = field(default_factory=list)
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
        check = LuckInvariantResult(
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


class LuckReconciliationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def reconcile_event(self, event_id: int) -> LuckEventReconciliationReport:
        """Run all 5 Phase 3 invariants against the specified LuckEvent."""
        event = self.db.get(LuckEvent, event_id)
        if event is None:
            report = LuckEventReconciliationReport(
                event_id=event_id,
                is_valid=False,
            )
            report.errors.append(f"LuckEvent #{event_id} not found.")
            return report

        report = LuckEventReconciliationReport(
            event_id=event_id,
            is_valid=True,
        )

        attempts = list(
            self.db.execute(
                select(LuckEventAttempt)
                .where(LuckEventAttempt.event_id == event_id)
                .order_by(LuckEventAttempt.id.asc())
            ).scalars().all()
        )

        report.total_attempts = len(attempts)
        winning_attempts = [a for a in attempts if a.is_win]
        losing_attempts = [a for a in attempts if not a.is_win]
        report.winning_attempts = len(winning_attempts)
        report.losing_attempts = len(losing_attempts)

        # -------------------------------------------------------------------
        # Invariant 1: Aggregate Winners Count Parity
        # -------------------------------------------------------------------
        actual_winners = len(winning_attempts)
        expected_winners = event.winners_count
        passed_1 = actual_winners == expected_winners
        report.add_check(
            num=1,
            name="Aggregate Winners Count Parity",
            passed=passed_1,
            details=(
                f"event.winners_count={expected_winners}, "
                f"COUNT(attempts WHERE is_win=True)={actual_winners}"
            ),
            expected=expected_winners,
            actual=actual_winners,
        )

        # -------------------------------------------------------------------
        # Invariant 2: Aggregate Distributed Budget Parity
        # -------------------------------------------------------------------
        actual_distributed = sum(
            (a.prize_credited for a in winning_attempts),
            Decimal("0.00"),
        )
        expected_distributed = event.distributed_budget
        passed_2 = actual_distributed == expected_distributed
        report.add_check(
            num=2,
            name="Aggregate Distributed Budget Parity",
            passed=passed_2,
            details=(
                f"event.distributed_budget={expected_distributed}, "
                f"SUM(prize_credited)={actual_distributed}"
            ),
            expected=expected_distributed,
            actual=actual_distributed,
        )

        # -------------------------------------------------------------------
        # Invariant 3: Per-Attempt Ticket Parity
        # -------------------------------------------------------------------
        ticket_parity_failures = []
        for a in attempts:
            ticket = self.db.get(CustomerTicket, a.ticket_id)
            if ticket is None:
                ticket_parity_failures.append(
                    f"Attempt {a.attempt_id}: ticket_id={a.ticket_id} not found."
                )
                continue
            if ticket.source_type != "LUCK_EVENT_BURN":
                ticket_parity_failures.append(
                    f"Attempt {a.attempt_id}: ticket.source_type={ticket.source_type!r}, expected 'LUCK_EVENT_BURN'."
                )
            if ticket.source_id != a.attempt_id:
                ticket_parity_failures.append(
                    f"Attempt {a.attempt_id}: ticket.source_id={ticket.source_id!r}, expected {a.attempt_id!r}."
                )
            if ticket.customer_id != a.customer_id:
                ticket_parity_failures.append(
                    f"Attempt {a.attempt_id}: ticket.customer_id={ticket.customer_id}, expected {a.customer_id}."
                )
            if ticket.delta != -a.tickets_burned:
                ticket_parity_failures.append(
                    f"Attempt {a.attempt_id}: ticket.delta={ticket.delta}, expected {-a.tickets_burned}."
                )

        passed_3 = len(ticket_parity_failures) == 0
        report.add_check(
            num=3,
            name="Per-Attempt Ticket Parity",
            passed=passed_3,
            details=(
                "All attempts match CustomerTicket burn ledger entries."
                if passed_3
                else f"{len(ticket_parity_failures)} ticket mismatches: {ticket_parity_failures[:3]}"
            ),
            expected=0,
            actual=len(ticket_parity_failures),
        )

        # -------------------------------------------------------------------
        # Invariant 4: Per-Attempt Winning Wallet Parity
        # -------------------------------------------------------------------
        winning_parity_failures = []
        for a in winning_attempts:
            if a.wallet_tx_id is None:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: wallet_tx_id is NULL."
                )
                continue
            if a.prize_credited <= Decimal("0.00"):
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: prize_credited={a.prize_credited} <= 0."
                )
                continue

            tx = self.db.get(WalletTransaction, a.wallet_tx_id)
            if tx is None:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: WalletTransaction #{a.wallet_tx_id} not found."
                )
                continue

            if tx.wallet_id != a.wallet_id:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.wallet_id={tx.wallet_id}, expected {a.wallet_id}."
                )
            if tx.customer_id != a.customer_id:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.customer_id={tx.customer_id}, expected {a.customer_id}."
                )
            if tx.currency != a.currency:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.currency={tx.currency!r}, expected {a.currency!r}."
                )
            if tx.type != "LUCK_EVENT_WIN":
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.type={tx.type!r}, expected 'LUCK_EVENT_WIN'."
                )
            if tx.reference_type != "LUCK_EVENT":
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.reference_type={tx.reference_type!r}, expected 'LUCK_EVENT'."
                )
            if tx.reference_id != a.attempt_id:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.reference_id={tx.reference_id!r}, expected {a.attempt_id!r}."
                )
            if tx.available_delta != a.prize_credited:
                winning_parity_failures.append(
                    f"Winning attempt {a.attempt_id}: tx.available_delta={tx.available_delta}, expected {a.prize_credited}."
                )

        passed_4 = len(winning_parity_failures) == 0
        report.add_check(
            num=4,
            name="Per-Attempt Winning Wallet Parity",
            passed=passed_4,
            details=(
                "All winning attempts match WalletTransaction prize credits."
                if passed_4
                else f"{len(winning_parity_failures)} wallet credit mismatches: {winning_parity_failures[:3]}"
            ),
            expected=0,
            actual=len(winning_parity_failures),
        )

        # -------------------------------------------------------------------
        # Invariant 5: Per-Attempt Losing Wallet Parity
        # -------------------------------------------------------------------
        losing_parity_failures = []
        for a in losing_attempts:
            if a.wallet_tx_id is not None:
                losing_parity_failures.append(
                    f"Losing attempt {a.attempt_id}: wallet_tx_id is NOT NULL ({a.wallet_tx_id})."
                )
            if a.prize_credited != Decimal("0.00"):
                losing_parity_failures.append(
                    f"Losing attempt {a.attempt_id}: prize_credited={a.prize_credited}, expected 0.00."
                )

            # Check that no WalletTransaction exists with reference_id == a.attempt_id
            rogue_tx = self.db.execute(
                select(WalletTransaction.id).where(
                    WalletTransaction.reference_type == "LUCK_EVENT",
                    WalletTransaction.reference_id == a.attempt_id,
                ).limit(1)
            ).scalar_one_or_none()
            if rogue_tx is not None:
                losing_parity_failures.append(
                    f"Losing attempt {a.attempt_id}: found unexpected WalletTransaction #{rogue_tx}."
                )

        passed_5 = len(losing_parity_failures) == 0
        report.add_check(
            num=5,
            name="Per-Attempt Losing Wallet Parity",
            passed=passed_5,
            details=(
                "All losing attempts have zero wallet transactions and zero prize."
                if passed_5
                else f"{len(losing_parity_failures)} losing parity mismatches: {losing_parity_failures[:3]}"
            ),
            expected=0,
            actual=len(losing_parity_failures),
        )

        return report

    def reconcile_all_events(self) -> list[LuckEventReconciliationReport]:
        """Reconcile all LuckEvents in the database."""
        event_ids = self.db.execute(select(LuckEvent.id).order_by(LuckEvent.id.asc())).scalars().all()
        return [self.reconcile_event(eid) for eid in event_ids]
