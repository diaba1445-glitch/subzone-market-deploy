"""app/services/ticket_service.py

Core Customer Ticket Domain Service Engine (Wallet Economy v2.7 — Phase 2).
Provides:
  - Pessimistic row-locking (Rank 8 CustomerTicketBalance FOR UPDATE).
  - Transactional BigInteger sequence allocation without gap creation on rollback.
  - Concurrency-safe zero-opening-balance creation via nested savepoints.
  - Authoritative single-use source identity: (source_type, source_id).
  - Strict source semantics:
      * same source + same delta -> idempotent replay
      * same source + different delta -> TicketSourceConflictError
      * same source claimed by another customer -> TicketSourceConflictError
  - Database-level source uniqueness with SAVEPOINT-based uniqueness collision recovery.
  - Caller-managed transactions (zero independent commit boundaries).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    CustomerTicket,
    CustomerTicketBalance,
    ImmutableLedgerError,
    utc_now,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class TicketError(Exception):
    """Base exception for all ticket domain errors."""
    pass


class CustomerNotFoundError(TicketError):
    """Raised when a requested customer or customer ticket balance does not exist."""
    pass


class InsufficientTicketsError(TicketError):
    """Raised when a ticket spend exceeds the customer's available ticket balance."""
    pass


class InvalidTicketAmountError(TicketError):
    """Raised when an invalid (non-positive, non-integer) ticket amount is provided."""
    pass


class TicketSourceConflictError(TicketError):
    """Raised when a source is reused with conflicting delta or by a different customer."""
    pass


# ---------------------------------------------------------------------------
# TicketService Implementation
# ---------------------------------------------------------------------------


class TicketService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # -----------------------------------------------------------------------
    # Balance Lifecycle & Resolution
    # -----------------------------------------------------------------------

    def get_or_create_balance(self, customer_id: int) -> CustomerTicketBalance:
        """Concurrency-safe customer ticket balance retrieval or initialization.

        Guarantees:
          - A customer has at most one CustomerTicketBalance row.
          - Initial state is strictly zero: available=0, earned=0, spent=0, next_sequence=1.
          - Safe against concurrent duplicate creation calls via nested SAVEPOINT.
          - On race condition, the outer transaction remains intact and usable.
        """
        balance = self.db.execute(
            select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == customer_id)
        ).scalar_one_or_none()
        if balance is not None:
            return balance

        try:
            with self.db.begin_nested():
                balance = CustomerTicketBalance(
                    customer_id=customer_id,
                    available_tickets=0,
                    total_earned_tickets=0,
                    total_spent_tickets=0,
                    next_sequence=1,
                )
                self.db.add(balance)
                self.db.flush()
                return balance
        except IntegrityError:
            # Concurrent worker won the creation race; query the committed row
            balance = self.db.execute(
                select(CustomerTicketBalance)
                .where(CustomerTicketBalance.customer_id == customer_id)
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if balance is not None:
                return balance
            raise

    def get_balance(self, customer_id: int) -> CustomerTicketBalance:
        """Retrieve existing customer ticket balance or initialize zero balance."""
        return self.get_or_create_balance(customer_id)

    def get_balance_for_update(self, customer_id: int) -> CustomerTicketBalance:
        """Acquire pessimistic row-level lock on CustomerTicketBalance at Rank 8.

        Rank 8 must always be locked BEFORE UserWallet (Rank 9) in mixed operations.
        Ensures strict serialization of per-customer ticket mutations.
        """
        balance = self.db.execute(
            select(CustomerTicketBalance)
            .where(CustomerTicketBalance.customer_id == customer_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if balance is not None:
            return balance

        # If row does not yet exist, create it inside nested savepoint first
        self.get_or_create_balance(customer_id)
        return self.db.execute(
            select(CustomerTicketBalance)
            .where(CustomerTicketBalance.customer_id == customer_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one()

    # -----------------------------------------------------------------------
    # Ticket Operations
    # -----------------------------------------------------------------------

    def earn_tickets(
        self,
        customer_id: int,
        amount: int,
        source_type: str,
        source_id: str,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CustomerTicket:
        """Credit tickets to customer's spendable ticket balance (delta > 0)."""
        return self._execute_mutation(
            customer_id=customer_id,
            amount=amount,
            delta=amount,
            source_type=source_type,
            source_id=source_id,
            description=description,
            metadata=metadata,
        )

    def spend_tickets(
        self,
        customer_id: int,
        amount: int,
        source_type: str,
        source_id: str,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CustomerTicket:
        """Debit tickets from customer's spendable ticket balance (delta < 0)."""
        return self._execute_mutation(
            customer_id=customer_id,
            amount=amount,
            delta=-amount,
            source_type=source_type,
            source_id=source_id,
            description=description,
            metadata=metadata,
        )

    # -----------------------------------------------------------------------
    # Ledger Query Utilities
    # -----------------------------------------------------------------------

    def get_tickets(
        self,
        customer_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CustomerTicket]:
        """Fetch customer ticket ledger entries ordered by sequence descending."""
        return list(
            self.db.execute(
                select(CustomerTicket)
                .where(CustomerTicket.customer_id == customer_id)
                .order_by(CustomerTicket.ticket_sequence.desc())
                .limit(limit)
                .offset(offset)
            ).scalars().all()
        )

    def _find_by_source(self, source_type: str, source_id: str) -> CustomerTicket | None:
        """Lookup ticket transaction by authoritative single-use business source."""
        return self.db.execute(
            select(CustomerTicket)
            .where(
                CustomerTicket.source_type == source_type,
                CustomerTicket.source_id == source_id,
            )
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

    # -----------------------------------------------------------------------
    # Internal Mutation Engine
    # -----------------------------------------------------------------------

    def _execute_mutation(
        self,
        customer_id: int,
        amount: int,
        delta: int,
        source_type: str,
        source_id: str,
        description: str | None,
        metadata: dict[str, Any] | None,
    ) -> CustomerTicket:
        """Atomic ticket ledger mutation engine.

        Steps:
          1. Validate amount is positive integer and source identifiers are non-empty.
          2. Pre-query check: if (source_type, source_id) exists, validate semantics:
               - customer_id mismatch -> TicketSourceConflictError
               - delta mismatch -> TicketSourceConflictError
               - match -> return existing ticket (idempotent replay)
          3. Acquire CustomerTicketBalance FOR UPDATE (Rank 8).
          4. Re-check pre-query under row-lock.
          5. Verify solvency for spending operations (available >= amount).
          6. Read current next_sequence transactionally.
          7. Insert CustomerTicket inside nested SAVEPOINT.
          8. Catch uniqueness collisions on SAVEPOINT:
               - nested savepoint rolls back cleanly without aborting outer transaction.
               - resolve committed ticket by (source_type, source_id).
               - validate ownership and delta semantics.
               - if match, refresh balance and return existing.
               - if mismatch, raise TicketSourceConflictError.
               - if source does not exist, re-raise original IntegrityError.
          9. Update materialized balance counters and increment next_sequence.
          10. Return persisted ticket (caller retains commit authority).
        """
        # Step 1: Input validation
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise InvalidTicketAmountError(
                f"Ticket amount must be a positive integer, got: {amount!r}"
            )

        if not source_type or not str(source_type).strip():
            raise TicketError("source_type must be a non-empty string.")
        if not source_id or not str(source_id).strip():
            raise TicketError("source_id must be a non-empty string.")

        source_type = str(source_type).strip()
        source_id = str(source_id).strip()

        # Step 2: Pre-query idempotency / conflict check
        existing = self._find_by_source(source_type, source_id)
        if existing is not None:
            self._validate_source_semantics(
                existing=existing,
                customer_id=customer_id,
                expected_delta=delta,
                source_type=source_type,
                source_id=source_id,
            )
            return existing

        # Step 3: Acquire pessimistic row lock on CustomerTicketBalance (Rank 8)
        balance = self.get_balance_for_update(customer_id)

        # Step 4: Re-check pre-query under row lock
        existing = self._find_by_source(source_type, source_id)
        if existing is not None:
            self._validate_source_semantics(
                existing=existing,
                customer_id=customer_id,
                expected_delta=delta,
                source_type=source_type,
                source_id=source_id,
            )
            return existing

        # Step 5: Solvency check for debits
        new_available = balance.available_tickets + delta
        if new_available < 0:
            raise InsufficientTicketsError(
                f"Customer {customer_id} has {balance.available_tickets} tickets, "
                f"but {amount} required."
            )

        # Step 6: Sequence allocation
        assigned_sequence = balance.next_sequence
        new_earned = balance.total_earned_tickets + (delta if delta > 0 else 0)
        new_spent = balance.total_spent_tickets + (-delta if delta < 0 else 0)

        # Step 7 & 8: Insert ledger entry inside nested savepoint for collision safety
        try:
            with self.db.begin_nested():
                ticket = CustomerTicket(
                    customer_id=customer_id,
                    ticket_sequence=assigned_sequence,
                    delta=delta,
                    balance_after=new_available,
                    source_type=source_type,
                    source_id=source_id,
                    description=description,
                    metadata_=metadata,
                )
                self.db.add(ticket)
                self.db.flush()

                # Step 9: Update materialized balance counters upon successful flush
                balance.available_tickets = new_available
                balance.total_earned_tickets = new_earned
                balance.total_spent_tickets = new_spent
                balance.next_sequence = assigned_sequence + 1

                self.db.flush()
                return ticket

        except IntegrityError:
            # Race condition occurred: a concurrent transaction inserted with the same
            # (source_type, source_id). The nested savepoint rolled back automatically.
            existing = self._find_by_source(source_type, source_id)
            if existing is not None:
                self._validate_source_semantics(
                    existing=existing,
                    customer_id=customer_id,
                    expected_delta=delta,
                    source_type=source_type,
                    source_id=source_id,
                )
                self.db.refresh(balance)
                return existing
            # Unrelated integrity error (e.g. FK error) -> do not swallow
            raise

    def _validate_source_semantics(
        self,
        existing: CustomerTicket,
        customer_id: int,
        expected_delta: int,
        source_type: str,
        source_id: str,
    ) -> None:
        """Enforce the authoritative Option A single-use business source semantics:

        ONE (source_type, source_id) = ONE CustomerTicket ledger mutation

        1. Customer ownership check:
           Customer A cannot claim Customer B's source -> TicketSourceConflictError
        2. Delta parity check:
           Different delta on existing source -> TicketSourceConflictError
        3. Match:
           Exact idempotent replay.
        """
        if existing.customer_id != customer_id:
            raise TicketSourceConflictError(
                f"Source ({source_type}, {source_id}) has already been claimed by customer {existing.customer_id}. "
                f"Customer {customer_id} cannot claim another customer's source."
            )
        if existing.delta != expected_delta:
            raise TicketSourceConflictError(
                f"Source ({source_type}, {source_id}) already exists with delta {existing.delta}, "
                f"which conflicts with requested delta {expected_delta}."
            )
