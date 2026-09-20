"""app/services/payout_reconciliation.py — Phase 5 Payout Reconciliation Job.

Polls non-terminal BinancePayoutAttempt rows, queries Binance for current
status, and applies the outcome via BinancePayoutService.apply_query_result().

## Safety invariants

    1. UNKNOWN is NEVER auto-resolved to FAILED on timeout or network error.
       A network error during query -> remain UNKNOWN.
    2. After query_attempt_count >= max_query_attempts, UNKNOWN ->
       MANUAL_REVIEW_REQUIRED.  This requires admin action.
    3. PENDING rows that have been PENDING > reconcile_interval * 2 are
       also queried (handles missed initial ACCEPTED response).
    4. No real Binance calls when payout is not configured.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..logging_config import log_event
from ..models import BinancePayoutAttempt, FinancialReservation, Order
from .binance_payout import (
    BinancePayoutService,
    PayoutParseResult,
    _STATUS_MRR,
    _STATUS_UNKNOWN,
    _STATUS_PENDING,
    _NON_TERMINAL_STATUSES,
    _TERMINAL_STATUSES,
)

if __name__ == "__main__":
    pass  # pragma: no cover

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Settings
    from ..integrations.binance.client import BinancePayClient

logger = logging.getLogger(__name__)


class PayoutReconciliationService:
    """Query and reconcile non-terminal BinancePayoutAttempt rows.

    Args:
        db:       SQLAlchemy session.
        settings: Application settings.
        client:   Optional injectable BinancePayClient for testing.
    """

    def __init__(
        self,
        db: Session,
        settings: "Settings",
        client: "BinancePayClient | None" = None,
    ) -> None:
        self._db       = db
        self._settings = settings
        self._client   = client

    def run_reconciliation_tick(self) -> dict[str, int]:
        """Process one reconciliation tick.

        Returns:
            Dict with counts: queried, resolved_success, resolved_failed,
            escalated_to_mrr, skipped_no_payout, errors.
        """
        stats: dict[str, int] = {
            "queried":           0,
            "resolved_success":  0,
            "resolved_failed":   0,
            "escalated_to_mrr":  0,
            "skipped_no_payout": 0,
            "errors":            0,
        }

        if not self._settings.binance_payout_is_configured():
            log_event(logger, "payout_reconcile_skip_not_configured")
            return stats

        # Load non-terminal attempts (limit to avoid large batches)
        attempts = self._load_non_terminal_attempts(limit=50)

        if not attempts:
            return stats

        log_event(logger, "payout_reconcile_tick_start",
            attempt_count=len(attempts),
        )

        payout_svc = BinancePayoutService(
            self._db, self._settings, client=self._client
        )

        for attempt in attempts:
            try:
                self._process_attempt(attempt, payout_svc, stats)
            except Exception as exc:
                stats["errors"] += 1
                logger.error(
                    "payout_reconcile_attempt_error attempt_id=%s exc_type=%s exc=%s",
                    attempt.id,
                    type(exc).__name__,
                    str(exc)[:200],
                    exc_info=True,
                )

        log_event(logger, "payout_reconcile_tick_done", **stats)
        return stats

    def _load_non_terminal_attempts(
        self, limit: int = 50
    ) -> list[BinancePayoutAttempt]:
        """Load non-terminal payout attempts ordered by created_at ascending."""
        return list(
            self._db.scalars(
                select(BinancePayoutAttempt)
                .where(
                    BinancePayoutAttempt.system_status.in_(_NON_TERMINAL_STATUSES),
                )
                .order_by(BinancePayoutAttempt.created_at)
                .limit(limit)
            )
        )

    def _process_attempt(
        self,
        attempt: BinancePayoutAttempt,
        payout_svc: BinancePayoutService,
        stats: dict[str, int],
    ) -> None:
        """Process a single attempt: check max queries, query, apply result."""
        max_queries = self._settings.binance_payout_max_query_attempts

        # Check if we've hit the max query limit
        if (
            attempt.system_status in (_STATUS_UNKNOWN, _STATUS_PENDING)
            and attempt.query_attempt_count >= max_queries
        ):
            self._escalate_to_manual_review(attempt, stats)
            return

        stats["queried"] += 1
        parse_result = payout_svc.query_attempt(attempt)
        payout_svc.apply_query_result(attempt, parse_result)
        self._db.commit()

        new_status = attempt.system_status
        if new_status == "SUCCESS":
            stats["resolved_success"] += 1
        elif new_status == "FAILED":
            stats["resolved_failed"] += 1
        elif new_status == _STATUS_MRR:
            stats["escalated_to_mrr"] += 1

        log_event(logger, "payout_reconcile_attempt_processed",
            attempt_id=attempt.id,
            order_id=attempt.order_id,
            new_status=new_status,
            query_count=attempt.query_attempt_count,
        )

    def _escalate_to_manual_review(
        self,
        attempt: BinancePayoutAttempt,
        stats: dict[str, int],
    ) -> None:
        """Escalate an UNKNOWN/PENDING attempt that hit max queries to MANUAL_REVIEW_REQUIRED."""
        log_event(logger, "payout_reconcile_max_queries_reached",
            attempt_id=attempt.id,
            order_id=attempt.order_id,
            query_count=attempt.query_attempt_count,
            current_status=attempt.system_status,
        )

        now = datetime.now(UTC)
        attempt.system_status = _STATUS_MRR
        attempt.updated_at    = now
        attempt.error_message = (
            f"Max query attempts ({attempt.query_attempt_count}) reached. "
            "Admin review required to determine financial outcome."
        )[:500]

        # Update order funding status projection
        order = self._db.scalar(
            select(Order).where(Order.internal_order_id == attempt.order_id)
        )
        if order:
            from ..state_machine import OrderFundingStatus
            order.funding_status = OrderFundingStatus.FUNDING_MANUAL_REVIEW.value

        self._db.commit()
        stats["escalated_to_mrr"] += 1

        log_event(logger, "payout_manual_review_required",
            attempt_id=attempt.id,
            order_id=attempt.order_id,
            query_count=attempt.query_attempt_count,
        )

