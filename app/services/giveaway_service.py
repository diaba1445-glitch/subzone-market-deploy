"""app/services/giveaway_service.py

Core Giveaway domain service engine.

Architecture:
  - Cryptographically secure ticket generation at creation time (secrets module).
  - Atomic database-level ticket claim using conditional UPDATE statement.
  - Strict database-backed participant acquisition & locking (SAVEPOINT + FOR UPDATE).
  - Unbypassable 1-hour cooldown per user per giveaway on non-winning attempts.
  - Winner uniqueness: a user can win each giveaway campaign at most once.
  - Immutable ticket parameters once a giveaway is activated.
  - Zero external I/O or Telegram/supplier calls inside database transactions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
import html
import logging
import math
import secrets
import threading
import time
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from ..config import Settings
from ..models import (
    AdminAuditLog,
    AuditLog,
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    NotificationDelivery,
    Product,
    Provider,
    User,
)
from ..providers.registry import get_supplier_provider
from ..state_machine import GiveawayStatus, validate_giveaway_transition
from .giveaway_notifications import (
    GIVEAWAY_EVENT_CANCELLED,
    GIVEAWAY_EVENT_COMPLETED,
    GIVEAWAY_EVENT_CREATED,
    GIVEAWAY_EVENT_WINNER_SELECTED,
    enqueue_giveaway_notification,
    enqueue_giveaway_attempt_notification,
)
from ..i18n import resolve_lang, t_btn, t_giveaway_completed_broadcast

# MVP Limits
MIN_TICKETS = 5
MAX_TICKETS = 50
MIN_WINNERS = 1
MAX_WINNERS = 20
COOLDOWN_SECONDS = 3600

# Cooldown Configuration Bounds
MIN_FREE_COOLDOWN_SECONDS = 60
MAX_FREE_COOLDOWN_SECONDS = 86400  # 24 hours
MIN_BONUS_COOLDOWN_SECONDS = 0
MAX_BONUS_COOLDOWN_SECONDS = 3600  # 1 hour
DEFAULT_FREE_COOLDOWN_SECONDS = 3600
DEFAULT_BONUS_COOLDOWN_SECONDS = 300


class AttemptResultType(StrEnum):
    WIN = "WIN"
    LOSS = "LOSS"
    ALREADY_CLAIMED = "ALREADY_CLAIMED"
    COOLDOWN_ACTIVE = "COOLDOWN_ACTIVE"
    ALREADY_WON = "ALREADY_WON"
    EXPIRED_OR_ENDED = "EXPIRED_OR_ENDED"
    INVALID_TICKET = "INVALID_TICKET"
    NOT_FOUND = "NOT_FOUND"


@dataclass(frozen=True)
class AttemptResult:
    type: AttemptResultType
    giveaway_id: int
    user_id: int
    ticket_number: int | None = None
    ticket_id: int | None = None
    winner_id: int | None = None
    remaining_cooldown_seconds: int = 0
    remaining_free_cooldown_seconds: int = 0
    remaining_bonus_cooldown_seconds: int = 0
    attempt_type: str = "FREE"  # "FREE" | "BONUS"
    message: str = ""


@dataclass(frozen=True)
class GiveawayStatistics:
    giveaway_id: int
    name: str
    status: str
    total_tickets: int
    winner_count: int
    claimed_winners: int
    remaining_prizes: int
    total_attempts: int
    unique_participants: int
    losses: int
    wins: int
    already_claimed: int
    win_probability_percent: float


def utc_now() -> datetime:
    return datetime.now(UTC)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class GiveawayService:
    """Core domain engine for SubZone Giveaway campaigns."""

    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings

    # -----------------------------------------------------------------------
    # Product Fulfillability Gate
    # -----------------------------------------------------------------------
    def assert_product_fulfillable(self, product_id: int) -> Product:
        """Verify that the prize product exists, is active, in-stock, and fulfillable."""
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product with ID {product_id} does not exist.")
        if not product.is_active:
            raise ValueError(f"Product '{product.name}' is deactivated.")
        if not product.availability:
            raise ValueError(f"Product '{product.name}' is currently out of stock.")
        if not product.supplier_product_id:
            raise ValueError(f"Product '{product.name}' has no supplier product code.")
        if not product.provider or not product.provider.is_active:
            raise ValueError(f"Product '{product.name}' is linked to an inactive provider.")

        # If settings provided, check provider configuration
        if self.settings is not None:
            try:
                get_supplier_provider(product.provider, self.settings)
            except (ValueError, RuntimeError) as exc:
                raise ValueError(f"Product '{product.name}' provider is not properly configured: {exc}") from exc

        return product

    # -----------------------------------------------------------------------
    # Campaign Creation & Ticket Generation
    # -----------------------------------------------------------------------
    def create_giveaway(
        self,
        name: str,
        product_id: int | None = None,
        ticket_count: int = 10,
        winner_count: int = 1,
        description: str | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        created_by: int | None = None,
        prize_type: str = "PRODUCT",
        winner_message: str | None = None,
        auto_broadcast_winners: bool = True,
        cooldown_seconds: int = DEFAULT_FREE_COOLDOWN_SECONDS,
        bonus_cooldown_seconds: int = DEFAULT_BONUS_COOLDOWN_SECONDS,
    ) -> Giveaway:
        """Create a new Giveaway campaign and atomically pre-generate all tickets."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Giveaway name cannot be empty.")

        # Validate counts
        if ticket_count < MIN_TICKETS or ticket_count > MAX_TICKETS:
            raise ValueError(f"Ticket count must be between {MIN_TICKETS} and {MAX_TICKETS}. Got {ticket_count}.")
        if winner_count < MIN_WINNERS or winner_count > min(ticket_count, MAX_WINNERS):
            raise ValueError(
                f"Winner count must be between {MIN_WINNERS} and {min(ticket_count, MAX_WINNERS)}. Got {winner_count}."
            )

        # Validate cooldown bounds
        if cooldown_seconds < MIN_FREE_COOLDOWN_SECONDS or cooldown_seconds > MAX_FREE_COOLDOWN_SECONDS:
            raise ValueError(
                f"Free turn cooldown must be between {MIN_FREE_COOLDOWN_SECONDS} and {MAX_FREE_COOLDOWN_SECONDS} seconds."
            )
        if bonus_cooldown_seconds < MIN_BONUS_COOLDOWN_SECONDS or bonus_cooldown_seconds > MAX_BONUS_COOLDOWN_SECONDS:
            raise ValueError(
                f"Bonus ticket cooldown must be between {MIN_BONUS_COOLDOWN_SECONDS} and {MAX_BONUS_COOLDOWN_SECONDS} seconds."
            )

        # Validate dates
        if starts_at is not None and ends_at is not None and ends_at <= starts_at:
            raise ValueError("Giveaway end time must be strictly after start time.")

        # Validate prize type & fulfillment requirement
        if prize_type == "CUSTOM_MESSAGE" or (product_id is None and winner_message):
            prize_type = "CUSTOM_MESSAGE"
            clean_msg = (winner_message or "").strip()
            if not clean_msg:
                raise ValueError("Winner message cannot be empty for custom message giveaway.")
            winner_message = clean_msg
            product_id = None
        else:
            prize_type = "PRODUCT"
            if product_id is None:
                raise ValueError("Product ID is required for catalog product giveaway.")
            self.assert_product_fulfillable(product_id)

        # Cryptographically select winning ticket numbers (secrets module)
        winning_numbers = set(
            secrets.SystemRandom().sample(range(1, ticket_count + 1), winner_count)
        )

        now = utc_now()
        giveaway = Giveaway(
            name=clean_name,
            product_id=product_id,
            prize_type=prize_type,
            winner_message=winner_message,
            description=description.strip() if description else None,
            winner_count=winner_count,
            ticket_count=ticket_count,
            status=GiveawayStatus.DRAFT.value,
            auto_broadcast_winners=auto_broadcast_winners,
            cooldown_seconds=cooldown_seconds,
            bonus_cooldown_seconds=bonus_cooldown_seconds,
            starts_at=starts_at,
            ends_at=ends_at,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.db.add(giveaway)
        self.db.flush()

        # Pre-generate persistent tickets
        tickets = [
            GiveawayTicket(
                giveaway_id=giveaway.id,
                number=num,
                is_winner=(num in winning_numbers),
                claimed_by_user_id=None,
                claimed_at=None,
                created_at=now,
            )
            for num in range(1, ticket_count + 1)
        ]
        self.db.add_all(tickets)

        # Audit log entry
        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(created_by) if created_by else "system",
                event_type="GIVEAWAY_CREATED",
                from_state=None,
                to_state=GiveawayStatus.DRAFT.value,
                details={
                    "giveaway_id": giveaway.id,
                    "name": clean_name,
                    "prize_type": prize_type,
                    "product_id": product_id,
                    "auto_broadcast_winners": auto_broadcast_winners,
                    "ticket_count": ticket_count,
                    "winner_count": winner_count,
                },
            )
        )
        if self.settings:
            enqueue_giveaway_notification(
                self.db,
                giveaway_id=giveaway.id,
                notification_type=GIVEAWAY_EVENT_CREATED,
                settings=self.settings,
            )
        self.db.commit()
        return giveaway

    # -----------------------------------------------------------------------
    # Lifecycle Management
    # -----------------------------------------------------------------------
    def activate_giveaway(self, giveaway_id: int, admin_user_id: int | None = None) -> Giveaway:
        """Transition giveaway from DRAFT or PAUSED/SCHEDULED to ACTIVE."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        target = GiveawayStatus.ACTIVE
        now = utc_now()
        if gw.starts_at and gw.starts_at > now and gw.status == GiveawayStatus.DRAFT.value:
            target = GiveawayStatus.SCHEDULED

        validate_giveaway_transition(gw.status, target)
        from_state = gw.status
        gw.status = target.value
        gw.updated_at = now

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=target.value,
                details={"giveaway_id": gw.id, "action": "activate"},
            )
        )
        self.db.commit()
        return gw

    def schedule_giveaway(
        self, giveaway_id: int, starts_at: datetime, admin_user_id: int | None = None
    ) -> Giveaway:
        """Schedule a DRAFT giveaway to activate at starts_at."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        now = utc_now()
        if starts_at <= now:
            raise ValueError("starts_at must be in the future.")
        if gw.ends_at and gw.ends_at <= starts_at:
            raise ValueError("ends_at must be strictly after starts_at.")

        validate_giveaway_transition(gw.status, GiveawayStatus.SCHEDULED)
        from_state = gw.status
        gw.starts_at = starts_at
        gw.status = GiveawayStatus.SCHEDULED.value
        gw.updated_at = now

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=GiveawayStatus.SCHEDULED.value,
                details={"giveaway_id": gw.id, "starts_at": starts_at.isoformat()},
            )
        )
        self.db.commit()
        return gw

    def pause_giveaway(self, giveaway_id: int, admin_user_id: int | None = None) -> Giveaway:
        """Pause an ACTIVE giveaway."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        validate_giveaway_transition(gw.status, GiveawayStatus.PAUSED)
        from_state = gw.status
        gw.status = GiveawayStatus.PAUSED.value
        gw.updated_at = utc_now()

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=GiveawayStatus.PAUSED.value,
                details={"giveaway_id": gw.id, "action": "pause"},
            )
        )
        self.db.commit()
        return gw

    def resume_giveaway(self, giveaway_id: int, admin_user_id: int | None = None) -> Giveaway:
        """Resume a PAUSED giveaway."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        validate_giveaway_transition(gw.status, GiveawayStatus.ACTIVE)
        from_state = gw.status
        gw.status = GiveawayStatus.ACTIVE.value
        gw.updated_at = utc_now()

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=GiveawayStatus.ACTIVE.value,
                details={"giveaway_id": gw.id, "action": "resume"},
            )
        )
        self.db.commit()
        return gw

    def cancel_giveaway(self, giveaway_id: int, admin_user_id: int | None = None) -> Giveaway:
        """Cancel a giveaway campaign permanently."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        validate_giveaway_transition(gw.status, GiveawayStatus.CANCELLED)
        from_state = gw.status
        gw.status = GiveawayStatus.CANCELLED.value
        gw.ended_at = utc_now()
        gw.updated_at = utc_now()

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=GiveawayStatus.CANCELLED.value,
                details={"giveaway_id": gw.id, "action": "cancel"},
            )
        )
        if from_state != GiveawayStatus.CANCELLED.value and self.settings:
            enqueue_giveaway_notification(
                self.db,
                giveaway_id=gw.id,
                notification_type=GIVEAWAY_EVENT_CANCELLED,
                settings=self.settings,
            )
        self.db.commit()
        return gw

    def end_giveaway(self, giveaway_id: int, admin_user_id: int | None = None) -> Giveaway:
        """Manually end an active giveaway campaign."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        validate_giveaway_transition(gw.status, GiveawayStatus.ENDED)
        from_state = gw.status
        gw.status = GiveawayStatus.ENDED.value
        gw.ended_at = utc_now()
        gw.updated_at = utc_now()

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_STATUS_CHANGED",
                from_state=from_state,
                to_state=GiveawayStatus.ENDED.value,
                details={"giveaway_id": gw.id, "action": "manual_end"},
            )
        )
        if from_state != GiveawayStatus.ENDED.value and self.settings:
            enqueue_giveaway_notification(
                self.db,
                giveaway_id=gw.id,
                notification_type=GIVEAWAY_EVENT_COMPLETED,
                settings=self.settings,
            )
        self.db.commit()
        if from_state != GiveawayStatus.ENDED.value:
            dispatch_giveaway_completion_broadcast(gw.id, self.settings)
        return gw

    # -----------------------------------------------------------------------
    # Participant Acquisition & Locking Protocol
    # -----------------------------------------------------------------------
    def _acquire_and_lock_participant(
        self, giveaway_id: int, user_id: int, now: datetime
    ) -> tuple[GiveawayParticipant, bool]:
        """Acquire and lock the canonical participant row with DB-level concurrency safety.

        Returns:
            (participant, is_first_ever_attempt)
        """
        # Attempt to find and lock existing row
        participant = self.db.scalar(
            select(GiveawayParticipant)
            .where(
                GiveawayParticipant.giveaway_id == giveaway_id,
                GiveawayParticipant.user_id == user_id,
            )
            .with_for_update()
        )
        if participant is not None:
            return participant, False

        # Row does not exist. Insert using a SAVEPOINT.
        try:
            with self.db.begin_nested():
                participant = GiveawayParticipant(
                    giveaway_id=giveaway_id,
                    user_id=user_id,
                    last_attempted_at=now,
                    is_winner=False,
                    created_at=now,
                    updated_at=now,
                )
                self.db.add(participant)
                self.db.flush()
                return participant, True
        except IntegrityError:
            # Another concurrent thread won the race to insert.
            # Re-select and acquire lock on the canonical row.
            participant = self.db.scalar(
                select(GiveawayParticipant)
                .where(
                    GiveawayParticipant.giveaway_id == giveaway_id,
                    GiveawayParticipant.user_id == user_id,
                )
                .with_for_update()
            )
            if participant is None:
                raise RuntimeError("Failed to acquire canonical giveaway participant row.")
            return participant, False

    # -----------------------------------------------------------------------
    # Core Participation & Ticket Evaluation Engine
    # -----------------------------------------------------------------------
    def process_ticket_attempt(
        self,
        giveaway_id: int,
        user_id: int,
        ticket_number: int,
    ) -> AttemptResult:
        """Process a user's ticket selection with database-enforced atomicity and cooldown."""
        now = utc_now()
        giveaway = self.db.get(Giveaway, giveaway_id)
        if giveaway is None:
            return AttemptResult(
                type=AttemptResultType.NOT_FOUND,
                giveaway_id=giveaway_id,
                user_id=user_id,
                message="Giveaway not found.",
            )

        # Lazy activation: if SCHEDULED and starts_at reached
        gw_starts = _ensure_utc(giveaway.starts_at)
        if giveaway.status == GiveawayStatus.SCHEDULED.value and gw_starts and gw_starts <= now:
            giveaway.status = GiveawayStatus.ACTIVE.value
            giveaway.updated_at = now
            self.db.flush()

        # Check expiration
        gw_ends = _ensure_utc(giveaway.ends_at)
        if gw_ends and gw_ends <= now:
            if giveaway.status == GiveawayStatus.ACTIVE.value:
                giveaway.status = GiveawayStatus.ENDED.value
                giveaway.ended_at = now
                giveaway.updated_at = now
                self.db.commit()
            return AttemptResult(
                type=AttemptResultType.EXPIRED_OR_ENDED,
                giveaway_id=giveaway_id,
                user_id=user_id,
                message="This giveaway has expired.",
            )

        # Check status
        if giveaway.status != GiveawayStatus.ACTIVE.value:
            return AttemptResult(
                type=AttemptResultType.EXPIRED_OR_ENDED,
                giveaway_id=giveaway_id,
                user_id=user_id,
                message=f"This giveaway is currently {giveaway.status.lower()}.",
            )

        # Validate ticket number bounds
        if ticket_number < 1 or ticket_number > giveaway.ticket_count:
            return AttemptResult(
                type=AttemptResultType.INVALID_TICKET,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                message=f"Ticket #{ticket_number} is out of bounds (1..{giveaway.ticket_count}).",
            )

        # Acquire and lock participant row
        participant, is_first = self._acquire_and_lock_participant(giveaway_id, user_id, now)

        # Evaluate prior win
        if not is_first and participant.is_winner:
            return AttemptResult(
                type=AttemptResultType.ALREADY_WON,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                message="You have already won this giveaway.",
            )

        free_cd = getattr(giveaway, "cooldown_seconds", None) or DEFAULT_FREE_COOLDOWN_SECONDS
        bonus_cd = getattr(giveaway, "bonus_cooldown_seconds", None) if getattr(giveaway, "bonus_cooldown_seconds", None) is not None else DEFAULT_BONUS_COOLDOWN_SECONDS

        # Authoritative timestamps
        # Fallback to last_attempted_at for unmigrated test fixtures if last_free_attempt_at is None
        last_free = _ensure_utc(participant.last_free_attempt_at)
        if last_free is None and not is_first and participant.last_bonus_attempt_at is None and participant.last_attempted_at is not None:
            last_free = _ensure_utc(participant.last_attempted_at)

        last_bonus = _ensure_utc(participant.last_bonus_attempt_at)

        # Free turn cooldown calculation
        if last_free is None:
            remaining_free = 0
        else:
            free_elapsed = (now - last_free).total_seconds()
            remaining_free = max(0, int(free_cd - free_elapsed))

        is_free_available = is_first or remaining_free == 0

        # Bonus cooldown calculation
        if last_bonus is None:
            remaining_bonus = 0
        else:
            bonus_elapsed = (now - last_bonus).total_seconds()
            remaining_bonus = max(0, int(bonus_cd - bonus_elapsed))

        # Check referral chances
        from .referral_service import ReferralService
        ref_svc = ReferralService(self.db, self.settings)
        avail_bonus_tickets = ref_svc.get_available_giveaway_chances_count(user_id, giveaway_id)

        # Explicit Attempt Type Decision:
        if is_free_available:
            # Case A: Free Turn is available -> CONSUME FREE TURN
            attempt_type = "FREE"
            participant.last_free_attempt_at = now
            participant.last_attempted_at = now
            participant.updated_at = now
            self.db.flush()

        elif avail_bonus_tickets > 0:
            # Case B: Free turn is on cooldown, but user has Bonus Tickets
            if remaining_bonus > 0:
                rem_mins = math.ceil(remaining_bonus / 60)
                time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
                return AttemptResult(
                    type=AttemptResultType.COOLDOWN_ACTIVE,
                    giveaway_id=giveaway_id,
                    user_id=user_id,
                    ticket_number=ticket_number,
                    remaining_cooldown_seconds=remaining_bonus,
                    remaining_free_cooldown_seconds=remaining_free,
                    remaining_bonus_cooldown_seconds=remaining_bonus,
                    attempt_type="BONUS",
                    message=f"Bonus ticket cooldown active. Please wait {time_str} before using another ticket.",
                )

            used_chance = ref_svc.consume_giveaway_chance(user_id, giveaway_id)
            if used_chance is None:
                rem_mins = math.ceil(remaining_free / 60)
                time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
                return AttemptResult(
                    type=AttemptResultType.COOLDOWN_ACTIVE,
                    giveaway_id=giveaway_id,
                    user_id=user_id,
                    ticket_number=ticket_number,
                    remaining_cooldown_seconds=remaining_free,
                    remaining_free_cooldown_seconds=remaining_free,
                    remaining_bonus_cooldown_seconds=0,
                    attempt_type="FREE",
                    message=f"Cooldown active. Please wait {time_str} or invite a friend to earn an instant ticket!",
                )

            # ABSOLUTE REQUIREMENT: Bonus Ticket usage MUST NOT modify participant.last_free_attempt_at!
            attempt_type = "BONUS"
            participant.last_bonus_attempt_at = now
            participant.last_attempted_at = now
            participant.updated_at = now
            self.db.flush()

        else:
            # Case C: Free turn is on cooldown and user has NO bonus tickets
            rem_mins = math.ceil(remaining_free / 60)
            time_str = f"{rem_mins} minute{'s' if rem_mins != 1 else ''}"
            return AttemptResult(
                type=AttemptResultType.COOLDOWN_ACTIVE,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                remaining_cooldown_seconds=remaining_free,
                remaining_free_cooldown_seconds=remaining_free,
                remaining_bonus_cooldown_seconds=remaining_bonus,
                attempt_type="FREE",
                message=f"Cooldown active. Please wait {time_str} or invite a friend to earn an instant ticket!",
            )

        # Evaluate ticket
        ticket = self.db.scalar(
            select(GiveawayTicket).where(
                GiveawayTicket.giveaway_id == giveaway_id,
                GiveawayTicket.number == ticket_number,
            )
        )
        if ticket is None:
            return AttemptResult(
                type=AttemptResultType.INVALID_TICKET,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                message="Ticket not found.",
            )

        # -------------------------------------------------------------------
        # Scenario A: Losing Ticket
        # -------------------------------------------------------------------
        if not ticket.is_winner:
            attempt_obj = GiveawayAttempt(
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                result=AttemptResultType.LOSS.value,
                attempted_at=now,
            )
            self.db.add(attempt_obj)
            self.db.flush()  # populate attempt_obj.id for idempotency key
            # Enqueue admin attempt notification (SAVEPOINT-isolated; does not break LOSS path)
            if self.settings:
                db_user = self.db.get(User, user_id)
                if db_user:
                    enqueue_giveaway_attempt_notification(
                        self.db,
                        attempt=attempt_obj,
                        user=db_user,
                        giveaway=giveaway,
                        result="LOSS",
                        settings=self.settings,
                    )
            self.db.commit()
            post_rem_free, post_rem_bonus = self.get_remaining_cooldowns(giveaway_id, user_id, now)
            return AttemptResult(
                type=AttemptResultType.LOSS,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                ticket_id=ticket.id,
                remaining_cooldown_seconds=post_rem_free if attempt_type == "FREE" else post_rem_bonus,
                remaining_free_cooldown_seconds=post_rem_free,
                remaining_bonus_cooldown_seconds=post_rem_bonus,
                attempt_type=attempt_type,
                message="Hard luck! This number was empty.",
            )

        # -------------------------------------------------------------------
        # Scenario B: Winning Ticket — Atomic Claim
        # -------------------------------------------------------------------
        claim_stmt = (
            update(GiveawayTicket)
            .where(
                GiveawayTicket.giveaway_id == giveaway_id,
                GiveawayTicket.number == ticket_number,
                GiveawayTicket.is_winner.is_(True),
                GiveawayTicket.claimed_by_user_id.is_(None),
            )
            .values(
                claimed_by_user_id=user_id,
                claimed_at=now,
            )
        )
        result = self.db.execute(claim_stmt)

        if result.rowcount == 1:
            # Atomic claim succeeded!
            participant.is_winner = True
            win_attempt_obj = GiveawayAttempt(
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                result=AttemptResultType.WIN.value,
                attempted_at=now,
            )
            self.db.add(win_attempt_obj)
            is_product_prize = bool(giveaway.product_id)
            winner = GiveawayWinner(
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_id=ticket.id,
                product_id=giveaway.product_id,
                order_id=None,
                fulfillment_status="PENDING" if is_product_prize else "DELIVERED",
                won_at=now,
                created_at=now,
                updated_at=now,
            )
            self.db.add(winner)
            self.db.flush()  # populate win_attempt_obj.id and winner.id

            # Phase 1C: Create zero-cost grant Order and Payment if catalog product
            if is_product_prize:
                from .orders import OrderService
                order_svc = OrderService(self.db, self.settings)
                order_svc.create_giveaway_order(winner.id)

            # Check if all prizes claimed -> auto-complete campaign
            claimed_count = (
                self.db.scalar(
                    select(func.count(GiveawayWinner.id)).where(GiveawayWinner.giveaway_id == giveaway_id)
                )
                or 0
            )
            was_auto_completed = False
            if claimed_count >= giveaway.winner_count:
                if giveaway.status != GiveawayStatus.ENDED.value:
                    giveaway.status = GiveawayStatus.ENDED.value
                    giveaway.ended_at = now
                    giveaway.updated_at = now
                    was_auto_completed = True

            # Enqueue winner selected notification
            if self.settings:
                enqueue_giveaway_notification(
                    self.db,
                    giveaway_id=giveaway_id,
                    notification_type=GIVEAWAY_EVENT_WINNER_SELECTED,
                    winner_id=winner.id,
                    order_id=winner.order_id,
                    settings=self.settings,
                )

                if was_auto_completed:
                    enqueue_giveaway_notification(
                        self.db,
                        giveaway_id=giveaway_id,
                        notification_type=GIVEAWAY_EVENT_COMPLETED,
                        settings=self.settings,
                    )

                # Enqueue win attempt notification (SAVEPOINT-isolated)
                db_user = self.db.get(User, user_id)
                if db_user:
                    enqueue_giveaway_attempt_notification(
                        self.db,
                        attempt=win_attempt_obj,
                        user=db_user,
                        giveaway=giveaway,
                        result="WIN",
                        settings=self.settings,
                    )

            self.db.commit()
            if was_auto_completed:
                dispatch_giveaway_completion_broadcast(giveaway_id, self.settings)
            post_rem_free, post_rem_bonus = self.get_remaining_cooldowns(giveaway_id, user_id, now)
            return AttemptResult(
                type=AttemptResultType.WIN,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                ticket_id=ticket.id,
                winner_id=winner.id,
                remaining_cooldown_seconds=post_rem_free if attempt_type == "FREE" else post_rem_bonus,
                remaining_free_cooldown_seconds=post_rem_free,
                remaining_bonus_cooldown_seconds=post_rem_bonus,
                attempt_type=attempt_type,
                message="Congratulations! You won the giveaway!",
            )
        else:
            # Winning ticket was already claimed by another user
            self.db.add(
                GiveawayAttempt(
                    giveaway_id=giveaway_id,
                    user_id=user_id,
                    ticket_number=ticket_number,
                    result=AttemptResultType.ALREADY_CLAIMED.value,
                    attempted_at=now,
                )
            )
            self.db.commit()
            return AttemptResult(
                type=AttemptResultType.ALREADY_CLAIMED,
                giveaway_id=giveaway_id,
                user_id=user_id,
                ticket_number=ticket_number,
                ticket_id=ticket.id,
                message="This winning number was already claimed by another user.",
            )

    # -----------------------------------------------------------------------
    # Queries & Statistics
    # -----------------------------------------------------------------------
    def get_giveaway(self, giveaway_id: int) -> Giveaway | None:
        """Return a giveaway by ID."""
        return self.db.get(Giveaway, giveaway_id)

    def get_active_giveaways(self) -> list[Giveaway]:
        """Return all currently active giveaways (READ-ONLY)."""
        return list(
            self.db.scalars(
                select(Giveaway)
                .where(Giveaway.status == GiveawayStatus.ACTIVE.value)
                .order_by(Giveaway.created_at.desc())
            )
        )

    def sync_giveaway_lifecycle(self, now: datetime | None = None) -> dict[str, int]:
        """Synchronize giveaway lifecycle states (SCHEDULED -> ACTIVE, ACTIVE -> ENDED, etc.).

        This method is concurrency-safe, idempotent, and performs transactional conditional updates.
        Returns:
            {"activated": int, "expired": int, "completed": int, "cancelled": int}
        """
        if now is None:
            now = utc_now()

        stats = {"activated": 0, "expired": 0, "completed": 0, "cancelled": 0}

        # 1. SCHEDULED -> CANCELLED (Anomaly: ends_at <= now before starts_at window opened)
        try:
            stale_scheduled_ids = list(
                self.db.scalars(
                    select(Giveaway.id).where(
                        Giveaway.status == GiveawayStatus.SCHEDULED.value,
                        Giveaway.ends_at.is_not(None),
                        Giveaway.ends_at <= now,
                    )
                )
            )
            for gw_id in stale_scheduled_ids:
                try:
                    res = self.db.execute(
                        update(Giveaway)
                        .where(
                            Giveaway.id == gw_id,
                            Giveaway.status == GiveawayStatus.SCHEDULED.value,
                        )
                        .values(
                            status=GiveawayStatus.CANCELLED.value,
                            ended_at=now,
                            updated_at=now,
                        )
                    )
                    if res.rowcount == 1:
                        self.db.add(
                            AuditLog(
                                order_id=None,
                                actor_type="system",
                                actor_id="system",
                                event_type="GIVEAWAY_STATUS_CHANGED",
                                from_state=GiveawayStatus.SCHEDULED.value,
                                to_state=GiveawayStatus.CANCELLED.value,
                                details={
                                    "giveaway_id": gw_id,
                                    "reason": "scheduled_window_expired_before_start",
                                },
                            )
                        )
                        if self.settings:
                            enqueue_giveaway_notification(
                                self.db,
                                giveaway_id=gw_id,
                                notification_type=GIVEAWAY_EVENT_CANCELLED,
                                settings=self.settings,
                                extra_data={"reason": "scheduled_window_expired_before_start"},
                            )
                        self.db.commit()
                        stats["cancelled"] += 1
                        logger.info("giveaway_lifecycle_scheduled_cancelled_expired_window: giveaway_id=%s", gw_id)
                except Exception:
                    self.db.rollback()
                    logger.exception("giveaway_lifecycle_scheduled_cancel_failed: giveaway_id=%s", gw_id)
        except Exception:
            logger.exception("giveaway_lifecycle_stale_scheduled_query_failed")

        # 2. SCHEDULED -> ACTIVE (starts_at <= now and (ends_at is None or ends_at > now))
        try:
            ready_scheduled_ids = list(
                self.db.scalars(
                    select(Giveaway.id).where(
                        Giveaway.status == GiveawayStatus.SCHEDULED.value,
                        Giveaway.starts_at.is_not(None),
                        Giveaway.starts_at <= now,
                        or_(Giveaway.ends_at.is_(None), Giveaway.ends_at > now),
                    )
                )
            )
            for gw_id in ready_scheduled_ids:
                try:
                    res = self.db.execute(
                        update(Giveaway)
                        .where(
                            Giveaway.id == gw_id,
                            Giveaway.status == GiveawayStatus.SCHEDULED.value,
                        )
                        .values(
                            status=GiveawayStatus.ACTIVE.value,
                            updated_at=now,
                        )
                    )
                    if res.rowcount == 1:
                        self.db.add(
                            AuditLog(
                                order_id=None,
                                actor_type="system",
                                actor_id="system",
                                event_type="GIVEAWAY_STATUS_CHANGED",
                                from_state=GiveawayStatus.SCHEDULED.value,
                                to_state=GiveawayStatus.ACTIVE.value,
                                details={
                                    "giveaway_id": gw_id,
                                    "reason": "scheduled_start",
                                },
                            )
                        )
                        self.db.commit()
                        stats["activated"] += 1
                        logger.info("giveaway_lifecycle_scheduled_activated: giveaway_id=%s", gw_id)
                except Exception:
                    self.db.rollback()
                    logger.exception("giveaway_lifecycle_activate_failed: giveaway_id=%s", gw_id)
        except Exception:
            logger.exception("giveaway_lifecycle_ready_scheduled_query_failed")

        # 3. ACTIVE -> ENDED (ends_at <= now)
        try:
            expired_active_ids = list(
                self.db.scalars(
                    select(Giveaway.id).where(
                        Giveaway.status == GiveawayStatus.ACTIVE.value,
                        Giveaway.ends_at.is_not(None),
                        Giveaway.ends_at <= now,
                    )
                )
            )
            for gw_id in expired_active_ids:
                try:
                    res = self.db.execute(
                        update(Giveaway)
                        .where(
                            Giveaway.id == gw_id,
                            Giveaway.status == GiveawayStatus.ACTIVE.value,
                        )
                        .values(
                            status=GiveawayStatus.ENDED.value,
                            ended_at=now,
                            updated_at=now,
                        )
                    )
                    if res.rowcount == 1:
                        self.db.add(
                            AuditLog(
                                order_id=None,
                                actor_type="system",
                                actor_id="system",
                                event_type="GIVEAWAY_STATUS_CHANGED",
                                from_state=GiveawayStatus.ACTIVE.value,
                                to_state=GiveawayStatus.ENDED.value,
                                details={
                                    "giveaway_id": gw_id,
                                    "reason": "automatic_expiry",
                                },
                            )
                        )
                        if self.settings:
                            enqueue_giveaway_notification(
                                self.db,
                                giveaway_id=gw_id,
                                notification_type=GIVEAWAY_EVENT_COMPLETED,
                                settings=self.settings,
                            )
                        self.db.commit()
                        dispatch_giveaway_completion_broadcast(gw_id, self.settings)
                        stats["expired"] += 1
                        logger.info("giveaway_lifecycle_active_expired: giveaway_id=%s", gw_id)
                except Exception:
                    self.db.rollback()
                    logger.exception("giveaway_lifecycle_expiry_failed: giveaway_id=%s", gw_id)
        except Exception:
            logger.exception("giveaway_lifecycle_expired_active_query_failed")

        # 4. ACTIVE -> ENDED (All winners claimed catch-up)
        try:
            active_gws = list(
                self.db.scalars(
                    select(Giveaway).where(Giveaway.status == GiveawayStatus.ACTIVE.value)
                )
            )
            for gw in active_gws:
                try:
                    if len(gw.winners) >= gw.winner_count:
                        res = self.db.execute(
                            update(Giveaway)
                            .where(
                                Giveaway.id == gw.id,
                                Giveaway.status == GiveawayStatus.ACTIVE.value,
                            )
                            .values(
                                status=GiveawayStatus.ENDED.value,
                                ended_at=now,
                                updated_at=now,
                            )
                        )
                        if res.rowcount == 1:
                            self.db.add(
                                AuditLog(
                                    order_id=None,
                                    actor_type="system",
                                    actor_id="system",
                                    event_type="GIVEAWAY_STATUS_CHANGED",
                                    from_state=GiveawayStatus.ACTIVE.value,
                                    to_state=GiveawayStatus.ENDED.value,
                                    details={
                                        "giveaway_id": gw.id,
                                        "reason": "all_prizes_claimed",
                                    },
                                )
                            )
                            if self.settings:
                                enqueue_giveaway_notification(
                                    self.db,
                                    giveaway_id=gw.id,
                                    notification_type=GIVEAWAY_EVENT_COMPLETED,
                                    settings=self.settings,
                                )
                            self.db.commit()
                            dispatch_giveaway_completion_broadcast(gw.id, self.settings)
                            stats["completed"] += 1
                            logger.info("giveaway_lifecycle_all_prizes_claimed_ended: giveaway_id=%s", gw.id)
                except Exception:
                    self.db.rollback()
                    logger.exception("giveaway_lifecycle_completion_check_failed: giveaway_id=%s", gw.id)
        except Exception:
            logger.exception("giveaway_lifecycle_active_completion_query_failed")

        return stats

    def get_all_giveaways(self) -> list[Giveaway]:
        """Return all giveaways ordered by creation date."""
        return list(self.db.scalars(select(Giveaway).order_by(Giveaway.created_at.desc())))

    def get_giveaway_tickets(self, giveaway_id: int) -> list[GiveawayTicket]:
        """Return all tickets for a giveaway ordered by number."""
        return list(
            self.db.scalars(
                select(GiveawayTicket)
                .where(GiveawayTicket.giveaway_id == giveaway_id)
                .order_by(GiveawayTicket.number.asc())
            )
        )

    def get_user_participation(self, giveaway_id: int, user_id: int) -> GiveawayParticipant | None:
        """Return participant record for a user in a giveaway."""
        return self.db.scalar(
            select(GiveawayParticipant).where(
                GiveawayParticipant.giveaway_id == giveaway_id,
                GiveawayParticipant.user_id == user_id,
            )
        )

    def get_remaining_cooldowns(
        self,
        giveaway_id: int,
        user_id: int,
        now: datetime | None = None,
    ) -> tuple[int, int]:
        """Return (remaining_free_cooldown_seconds, remaining_bonus_cooldown_seconds) dynamically.
        Always calculated dynamically from current time + last attempt timestamps + giveaway configuration.
        """
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            return 0, 0
        participant = self.get_user_participation(giveaway_id, user_id)
        if participant is None or participant.is_winner:
            return 0, 0

        current_time = _ensure_utc(now) if now is not None else utc_now()
        free_cd = getattr(gw, "cooldown_seconds", None) or DEFAULT_FREE_COOLDOWN_SECONDS
        bonus_cd = getattr(gw, "bonus_cooldown_seconds", None) if getattr(gw, "bonus_cooldown_seconds", None) is not None else DEFAULT_BONUS_COOLDOWN_SECONDS

        # Free cooldown
        last_free = _ensure_utc(participant.last_free_attempt_at)
        if last_free is None and participant.last_attempted_at is not None and participant.last_bonus_attempt_at is None:
            last_free = _ensure_utc(participant.last_attempted_at)

        if last_free is None:
            rem_free = 0
        else:
            elapsed_free = (current_time - last_free).total_seconds()
            rem_free = max(0, int(free_cd - elapsed_free))

        # Bonus cooldown
        last_bonus = _ensure_utc(participant.last_bonus_attempt_at)
        if last_bonus is None:
            rem_bonus = 0
        else:
            elapsed_bonus = (current_time - last_bonus).total_seconds()
            rem_bonus = max(0, int(bonus_cd - elapsed_bonus))

        return rem_free, rem_bonus

    def get_remaining_cooldown(
        self,
        giveaway_id: int,
        user_id: int,
        now: datetime | None = None,
    ) -> int:
        """Return remaining free cooldown seconds for user in giveaway (0 if no active cooldown)."""
        rem_free, _ = self.get_remaining_cooldowns(giveaway_id, user_id, now)
        return rem_free

    def update_giveaway_cooldowns(
        self,
        giveaway_id: int,
        cooldown_seconds: int | None = None,
        bonus_cooldown_seconds: int | None = None,
        admin_user_id: int | None = None,
    ) -> Giveaway:
        """Update cooldown configuration for a giveaway atomically with validation and audit log.
        Allowed on DRAFT, SCHEDULED, ACTIVE, PAUSED. Prohibited on ENDED, CANCELLED.
        """
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        if gw.status in (GiveawayStatus.ENDED.value, GiveawayStatus.CANCELLED.value):
            raise ValueError(f"Cannot update cooldowns for a {gw.status.lower()} giveaway.")

        details: dict[str, Any] = {"giveaway_id": giveaway_id}

        if cooldown_seconds is not None:
            if cooldown_seconds < MIN_FREE_COOLDOWN_SECONDS or cooldown_seconds > MAX_FREE_COOLDOWN_SECONDS:
                raise ValueError(
                    f"Free turn cooldown must be between {MIN_FREE_COOLDOWN_SECONDS} and {MAX_FREE_COOLDOWN_SECONDS} seconds."
                )
            details["old_cooldown_seconds"] = gw.cooldown_seconds
            details["new_cooldown_seconds"] = cooldown_seconds
            gw.cooldown_seconds = cooldown_seconds

        if bonus_cooldown_seconds is not None:
            if bonus_cooldown_seconds < MIN_BONUS_COOLDOWN_SECONDS or bonus_cooldown_seconds > MAX_BONUS_COOLDOWN_SECONDS:
                raise ValueError(
                    f"Bonus cooldown must be between {MIN_BONUS_COOLDOWN_SECONDS} and {MAX_BONUS_COOLDOWN_SECONDS} seconds."
                )
            details["old_bonus_cooldown_seconds"] = gw.bonus_cooldown_seconds
            details["new_bonus_cooldown_seconds"] = bonus_cooldown_seconds
            gw.bonus_cooldown_seconds = bonus_cooldown_seconds

        now = utc_now()
        gw.updated_at = now

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=str(admin_user_id) if admin_user_id else "system",
                event_type="GIVEAWAY_COOLDOWNS_UPDATED",
                from_state=gw.status,
                to_state=gw.status,
                details=details,
            )
        )
        self.db.commit()
        return gw

    def get_giveaway_statistics(self, giveaway_id: int) -> GiveawayStatistics:
        """Return aggregate operational statistics for a giveaway."""
        gw = self.db.get(Giveaway, giveaway_id)
        if gw is None:
            raise ValueError(f"Giveaway {giveaway_id} not found.")

        claimed_winners = (
            self.db.scalar(
                select(func.count(GiveawayWinner.id)).where(GiveawayWinner.giveaway_id == giveaway_id)
            )
            or 0
        )
        total_attempts = (
            self.db.scalar(
                select(func.count(GiveawayAttempt.id)).where(GiveawayAttempt.giveaway_id == giveaway_id)
            )
            or 0
        )
        unique_participants = (
            self.db.scalar(
                select(func.count(func.distinct(GiveawayAttempt.user_id))).where(
                    GiveawayAttempt.giveaway_id == giveaway_id
                )
            )
            or 0
        )
        losses = (
            self.db.scalar(
                select(func.count(GiveawayAttempt.id)).where(
                    GiveawayAttempt.giveaway_id == giveaway_id,
                    GiveawayAttempt.result == AttemptResultType.LOSS.value,
                )
            )
            or 0
        )
        wins = (
            self.db.scalar(
                select(func.count(GiveawayAttempt.id)).where(
                    GiveawayAttempt.giveaway_id == giveaway_id,
                    GiveawayAttempt.result == AttemptResultType.WIN.value,
                )
            )
            or 0
        )
        already_claimed = (
            self.db.scalar(
                select(func.count(GiveawayAttempt.id)).where(
                    GiveawayAttempt.giveaway_id == giveaway_id,
                    GiveawayAttempt.result == AttemptResultType.ALREADY_CLAIMED.value,
                )
            )
            or 0
        )

        remaining_prizes = max(0, gw.winner_count - claimed_winners)
        win_odds = (gw.winner_count / gw.ticket_count) * 100 if gw.ticket_count > 0 else 0.0

        return GiveawayStatistics(
            giveaway_id=gw.id,
            name=gw.name,
            status=gw.status,
            total_tickets=gw.ticket_count,
            winner_count=gw.winner_count,
            claimed_winners=claimed_winners,
            remaining_prizes=remaining_prizes,
            total_attempts=total_attempts,
            unique_participants=unique_participants,
            losses=losses,
            wins=wins,
            already_claimed=already_claimed,
            win_probability_percent=round(win_odds, 1),
        )


# ---------------------------------------------------------------------------
# Giveaway Completion Broadcast Functions
# ---------------------------------------------------------------------------

def dispatch_giveaway_completion_broadcast(
    giveaway_id: int,
    settings: Settings | None = None,
    db: Session | None = None,
) -> bool:
    """Atomically claim and asynchronously dispatch the giveaway completion broadcast.

    Enforces the single-worker invariant:
      ONE giveaway -> ONE successful broadcast claim -> ONE broadcast worker.
    Uses the database unique constraint on NotificationDelivery.idempotency_key for atomic claiming.
    Returns True if successfully claimed and dispatched; False if already claimed.
    """
    from ..config import get_settings
    from ..db import SessionLocal

    effective_settings = settings or get_settings()
    idem_key = f"giveaway:{giveaway_id}:COMPLETION_BROADCAST"

    claim_session = db if db is not None else SessionLocal()
    owns_session = (db is None)
    delivery_id: int | None = None
    claimed = False

    try:
        try:
            with claim_session.begin_nested():
                delivery = NotificationDelivery(
                    giveaway_id=giveaway_id,
                    notification_type="GIVEAWAY_COMPLETION_BROADCAST",
                    channel="telegram_broadcast",
                    recipient="all_users",
                    idempotency_key=idem_key,
                    status="CLAIMED",
                    payload={"giveaway_id": giveaway_id, "dispatched_at": datetime.now(UTC).isoformat()},
                )
                claim_session.add(delivery)
                claim_session.flush()
                delivery_id = delivery.id
            if owns_session:
                claim_session.commit()
            claimed = True
        except IntegrityError:
            if owns_session:
                claim_session.rollback()
            claimed = False
    except Exception as exc:
        logger.error(
            "giveaway_completion_broadcast_claim_failed gw_id=%s exc=%s",
            giveaway_id,
            exc,
            exc_info=True,
        )
        if owns_session:
            claim_session.rollback()
        claimed = False
    finally:
        if owns_session:
            claim_session.close()

    if not claimed:
        logger.info(
            "giveaway_completion_broadcast_skipped_already_claimed gw_id=%s",
            giveaway_id,
        )
        return False

    thread = threading.Thread(
        target=_run_giveaway_completion_broadcast,
        args=(giveaway_id, effective_settings, delivery_id),
        daemon=True,
        name=f"gw-completion-broadcast-{giveaway_id}",
    )
    thread.start()
    return True


def _run_giveaway_completion_broadcast(
    giveaway_id: int,
    settings: Settings,
    delivery_id: int | None = None,
) -> None:
    """Worker executing the mass broadcast to all registered bot users."""
    from ..db import SessionLocal
    from ..telegram import TelegramApiError, TelegramClient, keyboard

    total = 0
    sent_count = 0
    blocked_count = 0
    failed_count = 0

    db = SessionLocal()
    try:
        gw = db.get(Giveaway, giveaway_id)
        if not gw:
            logger.warning("giveaway_completion_broadcast_gw_not_found gw_id=%s", giveaway_id)
            if not delivery_id:
                delivery_id = db.scalar(
                    select(NotificationDelivery.id).where(
                        NotificationDelivery.idempotency_key == f"giveaway:{giveaway_id}:COMPLETION_BROADCAST"
                    )
                )
            if delivery_id:
                db.execute(
                    update(NotificationDelivery)
                    .where(NotificationDelivery.id == delivery_id)
                    .values(
                        status="FAILED",
                        last_error="Giveaway not found",
                        payload={"giveaway_id": giveaway_id, "error": "Giveaway not found"},
                    )
                )
                db.commit()
            return

        prizes_delivered = (
            db.scalar(
                select(func.count(GiveawayWinner.id)).where(
                    GiveawayWinner.giveaway_id == giveaway_id,
                    GiveawayWinner.fulfillment_status == "DELIVERED",
                )
            )
            or 0
        )
        total_prizes = gw.winner_count or 1
        participants = (
            db.scalar(
                select(func.count(func.distinct(GiveawayParticipant.user_id))).where(
                    GiveawayParticipant.giveaway_id == giveaway_id
                )
            )
            or 0
        )
        entries = (
            db.scalar(
                select(func.count(GiveawayAttempt.id)).where(
                    GiveawayAttempt.giveaway_id == giveaway_id
                )
            )
            or 0
        )

        miniapp_url = settings.get_effective_miniapp_url() if settings else ""

        # Pre-render localized broadcast message and buttons for "ar" and "en"
        cached_messages: dict[str, tuple[str, Any]] = {}
        for l_code in ("ar", "en"):
            b_text = t_giveaway_completed_broadcast(
                lang=l_code,
                gw_name=gw.name,
                prizes_delivered=prizes_delivered,
                total_prizes=total_prizes,
                participants=participants,
                entries=entries,
            )
            buttons: list[list[Any]] = []
            if miniapp_url:
                buttons.append([{"text": t_btn("open_store_miniapp", l_code), "web_app": {"url": miniapp_url}}])
            else:
                buttons.append([(t_btn("store_menu", l_code), "store")])
            cached_messages[l_code] = (b_text, keyboard(buttons))

        user_rows = list(
            db.execute(
                select(User.telegram_user_id, User.language_code)
                .where(User.telegram_user_id.is_not(None))
                .distinct()
            )
        )
        total = len(user_rows)

        rate = getattr(settings, "giveaway_broadcast_rate", 25)
        sleep_interval = 1.0 / max(1, rate)

        tg_client = TelegramClient(settings)

        for target_id, user_lang_code in user_rows:
            lang = resolve_lang(user_lang_code)
            text_to_send, markup_to_send = cached_messages[lang]
            try:
                tg_client.send_message(target_id, text_to_send, reply_markup=markup_to_send)
                sent_count += 1
            except TelegramApiError as exc:
                err_str = str(exc).lower()
                if any(w in err_str for w in ("blocked", "deactivated", "bot was blocked", "user is deactivated")):
                    blocked_count += 1
                else:
                    failed_count += 1
                logger.debug("gw_completion_broadcast_delivery_failed target_id=%s exc=%s", target_id, exc)
            except Exception as exc:
                failed_count += 1
                logger.debug("gw_completion_broadcast_unexpected_error target_id=%s exc=%s", target_id, exc)
            time.sleep(sleep_interval)

        if not delivery_id:
            delivery_id = db.scalar(
                select(NotificationDelivery.id).where(
                    NotificationDelivery.idempotency_key == f"giveaway:{giveaway_id}:COMPLETION_BROADCAST"
                )
            )

        if delivery_id:
            db.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == delivery_id)
                .values(
                    status="SENT" if (sent_count > 0 or total == 0) else "FAILED",
                    sent_at=datetime.now(UTC),
                    payload={
                        "giveaway_id": giveaway_id,
                        "total": total,
                        "sent": sent_count,
                        "blocked": blocked_count,
                        "failed": failed_count,
                        "completed_at": datetime.now(UTC).isoformat(),
                    },
                )
            )

        log_entry = AuditLog(
            actor_type="system",
            actor_id="giveaway_completion_broadcast",
            event_type="GIVEAWAY_COMPLETED_BROADCAST",
            details={
                "giveaway_id": giveaway_id,
                "total": total,
                "sent": sent_count,
                "blocked": blocked_count,
                "failed": failed_count,
            },
        )
        db.add(log_entry)
        db.commit()

        logger.info(
            "giveaway_completion_broadcast_finished gw_id=%s total=%s sent=%s blocked=%s failed=%s",
            giveaway_id,
            total,
            sent_count,
            blocked_count,
            failed_count,
        )
    except Exception as exc:
        logger.error(
            "run_giveaway_completion_broadcast_failed gw_id=%s exc=%s",
            giveaway_id,
            exc,
            exc_info=True,
        )
        try:
            db.rollback()
            if not delivery_id:
                delivery_id = db.scalar(
                    select(NotificationDelivery.id).where(
                        NotificationDelivery.idempotency_key == f"giveaway:{giveaway_id}:COMPLETION_BROADCAST"
                    )
                )
            if delivery_id:
                db.execute(
                    update(NotificationDelivery)
                    .where(NotificationDelivery.id == delivery_id)
                    .values(
                        status="FAILED",
                        last_error=str(exc)[:500],
                        payload={
                            "giveaway_id": giveaway_id,
                            "total": total,
                            "sent": sent_count,
                            "blocked": blocked_count,
                            "failed": failed_count,
                            "error": str(exc)[:500],
                            "crashed_at": datetime.now(UTC).isoformat(),
                        },
                    )
                )
                db.commit()
        except Exception:
            pass
    finally:
        db.close()
