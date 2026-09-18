"""app/services/luck_service.py

Core Luck Event / Instant Prize Engine Service (Wallet Economy v2.7 — Phase 3).
Provides:
  - Strict Lock Hierarchy:
      Rank 3 LuckEvent FOR UPDATE
      -> Rank 8 CustomerTicketBalance FOR UPDATE
      -> Rank 9 UserWallet FOR UPDATE
  - Single Global Root Identity: attempt_id (UUIDv4 canonical lowercase).
  - Precedence: Idempotency (Phase A) strictly precedes Eligibility evaluation (Phase B).
  - Existing committed attempts replay immutably forever regardless of event status.
  - Server-side UserWallet resolution (zero client-supplied wallet identifiers).
  - CSPRNG (secrets.randbelow(10000) + 1) roll evaluation.
  - Single nested savepoint containment for all Phase C mutations.
  - Cross-layer dimensional validation (post-credit assertion).
  - Constraint-specific IntegrityError recovery (uq_luck_event_attempt_id).
  - Terminal exhaustion semantics (EXHAUSTED cannot transition to ACTIVE).
  - Caller-managed transaction boundaries (zero internal commits).
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
import re
import secrets
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    CustomerTicketBalance,
    LuckEvent,
    LuckEventAttempt,
    UserWallet,
    utc_now,
)
from .ticket_service import (
    CustomerNotFoundError,
    InsufficientTicketsError,
    TicketService,
    TicketSourceConflictError,
)
from .wallet_service import (
    IdempotencyConflictError,
    WalletService,
    quantize_money,
)

logger = logging.getLogger(__name__)

UUIDV4_REGEX = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

VALID_STATUSES = frozenset({"DRAFT", "ACTIVE", "PAUSED", "EXHAUSTED", "COMPLETED", "ARCHIVED"})
TERMINAL_STATUSES = frozenset({"EXHAUSTED", "COMPLETED", "ARCHIVED"})


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class LuckEventError(Exception):
    """Base exception for all Luck Event domain errors."""
    pass


class LuckEventNotFoundError(LuckEventError):
    """Raised when a requested LuckEvent does not exist."""
    pass


class LuckEventNotActiveError(LuckEventError):
    """Raised when an attempt is made on an event that is not in ACTIVE status."""
    pass


class LuckEventExhaustedError(LuckEventError):
    """Raised when an attempt is made on an exhausted event."""
    pass


class LuckEventCompletedError(LuckEventError):
    """Raised when an attempt is made on a completed event."""
    pass


class LuckEventTimeWindowError(LuckEventError):
    """Raised when an attempt is made outside the event's valid time window."""
    pass


class InvalidLuckEventStateError(LuckEventError):
    """Raised when an illegal status transition is attempted on a LuckEvent."""
    pass


class InvalidConfigurationError(LuckEventError):
    """Raised when an illegal event configuration mutation is attempted."""
    pass


class AttemptError(LuckEventError):
    """Base exception for attempt-level errors."""
    pass


class InvalidAttemptIdError(AttemptError):
    """Raised when an attempt_id does not conform to canonical UUIDv4 format."""
    pass


class AttemptConflictError(AttemptError):
    """Raised when an attempt_id is reused across customers or events."""
    pass


class AttemptWalletMismatchError(AttemptError):
    """Raised when a returned WalletTransaction's dimensional identity
    (wallet_id, customer_id, currency) does not match the Phase 3 resolved wallet.

    Indicates that attempt_id has been committed under a different event or currency context.
    The savepoint rolls back cleanly on this error.
    """
    pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize datetime to UTC-aware datetime for robust comparison."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def evaluate_luck_outcome(roll: int, probability_bps: int) -> bool:
    """Evaluate whether a roll (1..10000) wins given probability in basis points (1..10000)."""
    return roll <= probability_bps


def _is_attempt_id_uniqueness_violation(exc: IntegrityError) -> bool:
    """Determine whether an IntegrityError specifically stems from uq_luck_event_attempt_id."""
    ATTEMPT_ID_CONSTRAINT = "uq_luck_event_attempt_id"
    PG_UNIQUE_VIOLATION = "23505"
    orig = getattr(exc, "orig", None)
    if orig is None:
        return ATTEMPT_ID_CONSTRAINT in str(exc)
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode is not None:
        if str(pgcode) != PG_UNIQUE_VIOLATION:
            return False
        diag = getattr(orig, "diag", None)
        if diag is not None:
            constraint_name = getattr(diag, "constraint_name", None)
            if constraint_name == ATTEMPT_ID_CONSTRAINT:
                return True
    return ATTEMPT_ID_CONSTRAINT in str(orig)


# ---------------------------------------------------------------------------
# LuckEventService Implementation
# ---------------------------------------------------------------------------


class LuckEventService:
    def __init__(
        self,
        db: Session,
        wallet_service: WalletService | None = None,
        ticket_service: TicketService | None = None,
    ) -> None:
        self.db = db
        self.wallet_service = wallet_service or WalletService(db)
        self.ticket_service = ticket_service or TicketService(db)

    # -----------------------------------------------------------------------
    # Query & Locking Primitives
    # -----------------------------------------------------------------------

    def get_event(self, event_id: int) -> LuckEvent:
        """Fetch a LuckEvent by ID without locking."""
        event = self.db.get(LuckEvent, event_id)
        if event is None:
            raise LuckEventNotFoundError(f"LuckEvent with id={event_id} does not exist.")
        return event

    def get_event_for_update(self, event_id: int) -> LuckEvent:
        """Acquire pessimistic row-level lock on LuckEvent at Rank 3 in the global lock hierarchy.

        Rank 3 must always be acquired BEFORE Rank 8 (CustomerTicketBalance)
        and Rank 9 (UserWallet).
        """
        event = self.db.execute(
            select(LuckEvent)
            .where(LuckEvent.id == event_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if event is None:
            raise LuckEventNotFoundError(f"LuckEvent with id={event_id} does not exist.")
        return event

    def _find_attempt_by_id(self, attempt_id: str) -> LuckEventAttempt | None:
        """Fetch a LuckEventAttempt by root attempt_id."""
        return self.db.execute(
            select(LuckEventAttempt)
            .where(LuckEventAttempt.attempt_id == attempt_id)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def _validate_attempt_semantics(
        self,
        existing: LuckEventAttempt,
        customer_id: int,
        event_id: int,
    ) -> None:
        """Validate ownership and event identity for an existing attempt replay."""
        if existing.customer_id != customer_id:
            raise AttemptConflictError(
                f"Attempt {existing.attempt_id!r} was performed by customer {existing.customer_id}, "
                f"cannot be claimed by customer {customer_id}."
            )
        if existing.event_id != event_id:
            raise AttemptConflictError(
                f"Attempt {existing.attempt_id!r} belongs to LuckEvent #{existing.event_id}, "
                f"cannot be replayed on LuckEvent #{event_id}."
            )

    # -----------------------------------------------------------------------
    # Event Lifecycle & Admin Management
    # -----------------------------------------------------------------------

    def create_event(
        self,
        name: str,
        ticket_cost: int,
        prize_amount: Decimal | str | int | float,
        budget_cap: Decimal | str | int | float,
        win_probability_basis_points: int,
        currency: str = "EGP",
        max_winners: int | None = None,
        starts_at: Any | None = None,
        ends_at: Any | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
        initial_status: str = "DRAFT",
    ) -> LuckEvent:
        """Create a new LuckEvent."""
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise InvalidConfigurationError("LuckEvent name cannot be empty.")

        currency = currency.strip().upper() if isinstance(currency, str) else ""
        if len(currency) != 3:
            raise InvalidConfigurationError("Currency must be a 3-character ISO code.")

        if not isinstance(ticket_cost, int) or ticket_cost <= 0:
            raise InvalidConfigurationError("ticket_cost must be a positive integer.")

        q_prize = quantize_money(prize_amount)
        if q_prize <= Decimal("0.00"):
            raise InvalidConfigurationError("prize_amount must be greater than zero.")

        q_cap = quantize_money(budget_cap)
        if q_cap < q_prize:
            raise InvalidConfigurationError("budget_cap cannot be less than prize_amount.")

        if (
            not isinstance(win_probability_basis_points, int)
            or win_probability_basis_points <= 0
            or win_probability_basis_points > 10000
        ):
            raise InvalidConfigurationError("win_probability_basis_points must be between 1 and 10000.")

        if max_winners is not None and (not isinstance(max_winners, int) or max_winners <= 0):
            raise InvalidConfigurationError("max_winners must be a positive integer or None.")

        s_utc = _ensure_utc(starts_at)
        e_utc = _ensure_utc(ends_at)
        if s_utc is not None and e_utc is not None and s_utc >= e_utc:
            raise InvalidConfigurationError("starts_at must be strictly before ends_at.")

        if initial_status not in ("DRAFT", "ACTIVE"):
            raise InvalidConfigurationError(f"Initial status must be DRAFT or ACTIVE, got {initial_status!r}.")

        event = LuckEvent(
            name=name,
            description=description,
            status=initial_status,
            currency=currency,
            ticket_cost=ticket_cost,
            prize_amount=q_prize,
            budget_cap=q_cap,
            distributed_budget=Decimal("0.00"),
            max_winners=max_winners,
            winners_count=0,
            is_exhausted=False,
            win_probability_basis_points=win_probability_basis_points,
            starts_at=starts_at,
            ends_at=ends_at,
            metadata_=metadata,
        )
        self.db.add(event)
        self.db.flush()
        return event

    def update_status(self, event_id: int, new_status: str) -> LuckEvent:
        """Transition LuckEvent lifecycle status under Rank 3 lock.

        Model B Terminal Exhaustion State Machine:
          DRAFT -> ACTIVE, ARCHIVED
          ACTIVE -> PAUSED, EXHAUSTED, COMPLETED, ARCHIVED
          PAUSED -> ACTIVE, COMPLETED, ARCHIVED
          EXHAUSTED -> COMPLETED, ARCHIVED (TERMINAL: cannot reactivate)
          COMPLETED -> ARCHIVED (TERMINAL: cannot reactivate)
          ARCHIVED -> (TERMINAL: no transitions)
        """
        new_status = new_status.strip().upper()
        if new_status not in VALID_STATUSES:
            raise InvalidLuckEventStateError(f"Invalid status: {new_status!r}.")

        event = self.get_event_for_update(event_id)
        current = event.status

        if current == new_status:
            return event

        # Terminal state transitions
        if current == "ARCHIVED":
            raise InvalidLuckEventStateError("Cannot transition out of ARCHIVED status.")

        if current == "COMPLETED" and new_status != "ARCHIVED":
            raise InvalidLuckEventStateError(
                f"Cannot transition COMPLETED event to '{new_status}'. Only ARCHIVED is permitted."
            )

        if current == "EXHAUSTED" and new_status not in ("COMPLETED", "ARCHIVED"):
            raise InvalidLuckEventStateError(
                f"Cannot transition EXHAUSTED event to '{new_status}'. "
                "Exhaustion is terminal; only COMPLETED or ARCHIVED is permitted."
            )

        # Standard state transitions
        allowed = {
            "DRAFT": {"ACTIVE", "ARCHIVED"},
            "ACTIVE": {"PAUSED", "EXHAUSTED", "COMPLETED", "ARCHIVED"},
            "PAUSED": {"ACTIVE", "COMPLETED", "ARCHIVED"},
            "EXHAUSTED": {"COMPLETED", "ARCHIVED"},
            "COMPLETED": {"ARCHIVED"},
        }

        if new_status not in allowed.get(current, set()):
            raise InvalidLuckEventStateError(
                f"Illegal transition from '{current}' to '{new_status}'."
            )

        if new_status == "EXHAUSTED":
            event.is_exhausted = True

        event.status = new_status
        self.db.flush()
        return event

    def update_event_configuration(
        self,
        event_id: int,
        name: str | None = None,
        description: str | None = None,
        budget_cap: Decimal | str | int | float | None = None,
        max_winners: int | None = None,
        starts_at: Any | None = None,
        ends_at: Any | None = None,
        ticket_cost: int | None = None,
        prize_amount: Decimal | str | int | float | None = None,
        win_probability_basis_points: int | None = None,
        currency: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LuckEvent:
        """Update event configuration parameters under Rank 3 lock.

        Invariants:
          - If attempts already exist: core financial parameters (ticket_cost, prize_amount,
            currency, win_probability_basis_points) are strictly IMMUTABLE.
          - budget_cap can only be INCREASED while active, never lowered below distributed_budget.
          - max_winners can only be INCREASED while active, never lowered below winners_count.
          - If event is in a terminal state (EXHAUSTED, COMPLETED, ARCHIVED), configuration
            cannot be modified.
        """
        event = self.get_event_for_update(event_id)

        if event.status in TERMINAL_STATUSES:
            raise InvalidLuckEventStateError(
                f"Cannot configure LuckEvent in terminal status '{event.status}'."
            )

        # Check attempt existence
        has_attempts = self.db.execute(
            select(LuckEventAttempt.id).where(LuckEventAttempt.event_id == event.id).limit(1)
        ).scalar_one_or_none() is not None

        if has_attempts:
            if ticket_cost is not None and ticket_cost != event.ticket_cost:
                raise InvalidConfigurationError("Cannot change ticket_cost after attempts exist.")
            if prize_amount is not None and quantize_money(prize_amount) != event.prize_amount:
                raise InvalidConfigurationError("Cannot change prize_amount after attempts exist.")
            if currency is not None and currency.strip().upper() != event.currency:
                raise InvalidConfigurationError("Cannot change currency after attempts exist.")
            if win_probability_basis_points is not None and win_probability_basis_points != event.win_probability_basis_points:
                raise InvalidConfigurationError("Cannot change win_probability_basis_points after attempts exist.")

            if budget_cap is not None:
                q_cap = quantize_money(budget_cap)
                if q_cap < event.budget_cap:
                    raise InvalidConfigurationError(
                        f"budget_cap can only be increased after attempts exist. Current: {event.budget_cap}, Requested: {q_cap}"
                    )
                if q_cap < event.distributed_budget:
                    raise InvalidConfigurationError(
                        f"budget_cap cannot be less than distributed_budget ({event.distributed_budget})."
                    )
                event.budget_cap = q_cap

            if max_winners is not None:
                if event.max_winners is not None and max_winners < event.max_winners:
                    raise InvalidConfigurationError(
                        f"max_winners can only be increased. Current: {event.max_winners}, Requested: {max_winners}"
                    )
                if max_winners < event.winners_count:
                    raise InvalidConfigurationError(
                        f"max_winners cannot be less than winners_count ({event.winners_count})."
                    )
                event.max_winners = max_winners
        else:
            # No attempts yet - full configuration allowed
            if ticket_cost is not None:
                if not isinstance(ticket_cost, int) or ticket_cost <= 0:
                    raise InvalidConfigurationError("ticket_cost must be a positive integer.")
                event.ticket_cost = ticket_cost

            if prize_amount is not None:
                q_prize = quantize_money(prize_amount)
                if q_prize <= Decimal("0.00"):
                    raise InvalidConfigurationError("prize_amount must be positive.")
                event.prize_amount = q_prize

            if budget_cap is not None:
                q_cap = quantize_money(budget_cap)
                if q_cap < event.prize_amount:
                    raise InvalidConfigurationError("budget_cap cannot be less than prize_amount.")
                event.budget_cap = q_cap

            if currency is not None:
                c = currency.strip().upper()
                if len(c) != 3:
                    raise InvalidConfigurationError("currency must be a 3-character code.")
                event.currency = c

            if win_probability_basis_points is not None:
                if (
                    not isinstance(win_probability_basis_points, int)
                    or win_probability_basis_points <= 0
                    or win_probability_basis_points > 10000
                ):
                    raise InvalidConfigurationError("win_probability_basis_points must be 1..10000.")
                event.win_probability_basis_points = win_probability_basis_points

            if max_winners is not None:
                if not isinstance(max_winners, int) or max_winners <= 0:
                    raise InvalidConfigurationError("max_winners must be a positive integer.")
                event.max_winners = max_winners

        if name is not None:
            n = name.strip()
            if not n:
                raise InvalidConfigurationError("Event name cannot be empty.")
            event.name = n

        if description is not None:
            event.description = description

        # Validate time window cross-constraint BEFORE mutating the model.
        # Resolve the effective starts_at and ends_at using the proposed new value
        # (if supplied by the caller) or the current stored value.
        proposed_starts = starts_at if starts_at is not None else event.starts_at
        proposed_ends = ends_at if ends_at is not None else event.ends_at
        s_utc = _ensure_utc(proposed_starts)
        e_utc = _ensure_utc(proposed_ends)
        if s_utc and e_utc and s_utc >= e_utc:
            raise InvalidConfigurationError("starts_at must be strictly before ends_at.")

        if starts_at is not None:
            event.starts_at = starts_at

        if ends_at is not None:
            event.ends_at = ends_at


        if metadata is not None:
            event.metadata_ = metadata

        self.db.flush()
        return event

    # -----------------------------------------------------------------------
    # Play Execution Engine (The Core Protocol)
    # -----------------------------------------------------------------------

    def play(
        self,
        customer_id: int,
        event_id: int,
        attempt_id: str,
        rng_roll_override: int | None = None,
    ) -> LuckEventAttempt:
        """Execute a play attempt on a LuckEvent.

        Protocol:
          PHASE A — Idempotency (Precedes all eligibility checks):
            Step 1: Pre-query attempt_id before locking.
            Step 2: Acquire LuckEvent FOR UPDATE (Rank 3).
            Step 3: Re-check attempt_id after lock acquisition.
            -> If attempt exists: validate customer_id and event_id, return immutable attempt.

          PHASE B — Eligibility (Evaluated only for new attempts):
            Step 4: Time window -> Status -> Terminal Exhaustion -> Budget Cap & Winner Limits.
            Step 5: Acquire CustomerTicketBalance FOR UPDATE (Rank 8) & verify solvency.
            Step 6: Resolve & Acquire UserWallet FOR UPDATE (Rank 9).
            Step 7: CSPRNG roll & deterministic outcome evaluation.

          PHASE C — Execution (Contained inside a SINGLE nested savepoint):
            - TicketService.spend_tickets(source_type="LUCK_EVENT_BURN", source_id=attempt_id)
            - If win: WalletService.credit(reference_type="LUCK_EVENT", reference_id=attempt_id)
            - Phase 3 Post-Credit Dimensional Assertion (wallet_id, customer_id, currency)
            - Update LuckEvent distributed_budget & winners_count & check terminal exhaustion
            - Insert LuckEventAttempt with immutable snapshot values
            - Return persisted attempt (caller manages final commit)
        """
        # Format validation
        if not isinstance(attempt_id, str) or not UUIDV4_REGEX.match(attempt_id):
            raise InvalidAttemptIdError(
                f"Invalid attempt_id: {attempt_id!r}. Must be a canonical lowercase UUIDv4 string."
            )

        # ────────────────────────────────────────────────────────────────────
        # PHASE A: IDEMPOTENCY (before any eligibility evaluation)
        # ────────────────────────────────────────────────────────────────────

        # Step 1: Pre-query check before locking
        existing = self._find_attempt_by_id(attempt_id)
        if existing is not None:
            self._validate_attempt_semantics(existing, customer_id, event_id)
            return existing

        # Step 2: Acquire LuckEvent FOR UPDATE (Rank 3)
        event = self.get_event_for_update(event_id)

        # Step 3: Re-check attempt after lock acquisition
        existing = self._find_attempt_by_id(attempt_id)
        if existing is not None:
            self._validate_attempt_semantics(existing, customer_id, event_id)
            return existing

        # ────────────────────────────────────────────────────────────────────
        # PHASE B: ELIGIBILITY (only for NEW attempts)
        # ────────────────────────────────────────────────────────────────────

        # Step 4: Time window -> Status -> Exhaustion -> Limits
        now = utc_now()
        starts_at_utc = _ensure_utc(event.starts_at)
        if starts_at_utc and now < starts_at_utc:
            raise LuckEventTimeWindowError(f"LuckEvent #{event.id} has not started yet.")

        ends_at_utc = _ensure_utc(event.ends_at)
        if ends_at_utc and now > ends_at_utc:
            if event.status != "COMPLETED":
                event.status = "COMPLETED"
                self.db.flush()
            raise LuckEventCompletedError(f"LuckEvent #{event.id} time window has ended.")

        if event.status == "EXHAUSTED" or event.is_exhausted:
            raise LuckEventExhaustedError(f"LuckEvent #{event.id} is exhausted.")

        if event.status == "COMPLETED":
            raise LuckEventCompletedError(f"LuckEvent #{event.id} is completed.")

        if event.status != "ACTIVE":
            raise LuckEventNotActiveError(
                f"LuckEvent #{event.id} is '{event.status}', not ACTIVE."
            )

        # Check remaining budget and winner cap
        remaining_budget = event.budget_cap - event.distributed_budget
        if remaining_budget < event.prize_amount:
            event.is_exhausted = True
            event.status = "EXHAUSTED"
            self.db.flush()
            raise LuckEventExhaustedError(
                f"LuckEvent #{event.id} remaining budget ({remaining_budget}) is less than prize ({event.prize_amount})."
            )

        if event.max_winners is not None and event.winners_count >= event.max_winners:
            event.is_exhausted = True
            event.status = "EXHAUSTED"
            self.db.flush()
            raise LuckEventExhaustedError(
                f"LuckEvent #{event.id} max winners limit ({event.max_winners}) reached."
            )

        # Step 5: Acquire CustomerTicketBalance FOR UPDATE (Rank 8)
        ticket_balance = self.ticket_service.get_balance_for_update(customer_id)
        if ticket_balance.available_tickets < event.ticket_cost:
            raise InsufficientTicketsError(
                f"Customer {customer_id} has {ticket_balance.available_tickets} tickets, "
                f"required {event.ticket_cost} for LuckEvent #{event.id}."
            )

        # Step 6: Resolve & Acquire UserWallet FOR UPDATE (Rank 9)
        wallet = self.wallet_service.get_or_create_wallet(customer_id, event.currency)
        wallet = self.wallet_service.get_wallet_for_update(wallet.id)

        # Step 7: Deterministic Outcome Evaluation
        if rng_roll_override is not None:
            roll = rng_roll_override
        else:
            roll = secrets.randbelow(10000) + 1

        is_win = evaluate_luck_outcome(roll, event.win_probability_basis_points)

        # ────────────────────────────────────────────────────────────────────
        # PHASE C: EXECUTION — ALL mutations inside a SINGLE savepoint
        # ────────────────────────────────────────────────────────────────────

        try:
            with self.db.begin_nested():
                # 1. Ticket Burn
                ticket = self.ticket_service.spend_tickets(
                    customer_id=customer_id,
                    amount=event.ticket_cost,
                    source_type="LUCK_EVENT_BURN",
                    source_id=attempt_id,
                    description=f"Play on LuckEvent #{event.id}",
                )

                # 2. Wallet Credit if Win
                wallet_tx = None
                prize_credited = Decimal("0.00")
                if is_win:
                    prize_credited = event.prize_amount
                    wallet_tx = self.wallet_service.credit(
                        wallet_id=wallet.id,
                        amount=event.prize_amount,
                        type="LUCK_EVENT_WIN",
                        reference_type="LUCK_EVENT",
                        reference_id=attempt_id,
                        description=f"Won prize in LuckEvent #{event.id}",
                    )

                    # ── Phase 3 Post-Credit Dimensional Assertion ──────────────
                    # WalletService._find_existing_tx uses a globally-scoped reference
                    # lookup with no wallet_id filter. In cross-event/cross-currency races,
                    # credit() may return a WalletTransaction from a different wallet.
                    # Validate dimensions before writing LuckEventAttempt.
                    if (
                        wallet_tx.wallet_id != wallet.id
                        or wallet_tx.customer_id != customer_id
                        or wallet_tx.currency != event.currency
                    ):
                        raise AttemptWalletMismatchError(
                            f"Attempt {attempt_id!r}: WalletTransaction {wallet_tx.id} belongs to "
                            f"wallet={wallet_tx.wallet_id}/customer={wallet_tx.customer_id}/"
                            f"currency={wallet_tx.currency!r}. Expected wallet={wallet.id}/"
                            f"customer={customer_id}/currency={event.currency!r}."
                        )
                    # ── End Dimensional Assertion ──────────────────────────────

                    # 3. Counter mutations — inside savepoint, rolled back atomically
                    event.distributed_budget += event.prize_amount
                    event.winners_count += 1
                    if (
                        event.distributed_budget >= event.budget_cap
                        or (event.budget_cap - event.distributed_budget) < event.prize_amount
                        or (event.max_winners is not None and event.winners_count >= event.max_winners)
                    ):
                        event.is_exhausted = True
                        event.status = "EXHAUSTED"

                # 4. Attempt Record Insertion
                attempt = LuckEventAttempt(
                    attempt_id=attempt_id,
                    event_id=event.id,
                    customer_id=customer_id,
                    wallet_id=wallet.id,
                    currency=event.currency,
                    ticket_cost_snapshot=event.ticket_cost,
                    prize_amount_snapshot=event.prize_amount,
                    probability_bps_snapshot=event.win_probability_basis_points,
                    tickets_burned=event.ticket_cost,
                    ticket_id=ticket.id,
                    rng_roll=roll,
                    threshold=event.win_probability_basis_points,
                    is_win=is_win,
                    prize_credited=prize_credited,
                    wallet_tx_id=wallet_tx.id if wallet_tx else None,
                )
                self.db.add(attempt)
                self.db.flush()
                return attempt

        except TicketSourceConflictError as exc:
            # Cross-customer ticket hijacking or source conflict. Savepoint rolled back.
            # Surface as AttemptConflictError.
            raise AttemptConflictError(
                f"Attempt {attempt_id!r} has ticket source conflict: {exc}"
            ) from exc

        except AttemptWalletMismatchError:
            # Cross-event/cross-currency wallet mismatch. Savepoint rolled back cleanly.
            raise

        except IdempotencyConflictError:
            # Semantic mismatch on wallet reference.
            raise

        except IntegrityError as exc:
            # Check if this is a uniqueness violation on uq_luck_event_attempt_id
            if not _is_attempt_id_uniqueness_violation(exc):
                raise
            existing = self._find_attempt_by_id(attempt_id)
            if existing is not None:
                self._validate_attempt_semantics(existing, customer_id, event_id)
                return existing
            raise

    # -----------------------------------------------------------------------
    # Lifecycle Synchronization (GAP-10)
    # -----------------------------------------------------------------------

    def sync_lifecycle(self) -> int:
        """Transition expired ACTIVE LuckEvents to COMPLETED.

        Runs under a Rank 3 per-event lock. Safe to call from the periodic
        jobs loop every tick. Returns the count of events transitioned.

        Transitions:
          - ACTIVE events whose ends_at < now → COMPLETED
        """
        now = utc_now()
        expired_ids = list(
            self.db.scalars(
                select(LuckEvent.id).where(
                    LuckEvent.status == "ACTIVE",
                    LuckEvent.ends_at.is_not(None),
                    LuckEvent.ends_at < now,
                )
            )
        )
        transitioned = 0
        for event_id in expired_ids:
            try:
                event = self.db.execute(
                    select(LuckEvent)
                    .where(LuckEvent.id == event_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                ).scalar_one_or_none()
                if event is None:
                    continue
                # Re-check under lock: another worker may have already transitioned it
                if event.status != "ACTIVE" or event.ends_at is None or event.ends_at >= now:
                    continue
                event.status = "COMPLETED"
                event.updated_at = now
                self.db.flush()
                transitioned += 1
                logger.info(
                    "luck_lifecycle_sync_completed: event_id=%s ends_at=%s",
                    event_id,
                    event.ends_at,
                )
            except Exception:
                logger.exception("luck_lifecycle_sync_error: event_id=%s", event_id)
        if transitioned:
            self.db.commit()
        return transitioned
