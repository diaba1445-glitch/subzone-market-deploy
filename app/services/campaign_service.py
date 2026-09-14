"""app/services/campaign_service.py

Promotional Campaigns & Weighted Raffle Draw Engine Service.
Provides campaign management, multi-rule qualification and ticket ledger tracking,
immutable frozen draw snapshots, CSPRNG commit/reveal weighted draw selection,
manual claim lifecycle management, and outbox notification queuing.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import math
import secrets
from bisect import bisect_left
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    Campaign,
    CampaignDraw,
    CampaignDrawSnapshot,
    CampaignEntry,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    NotificationDelivery,
    Order,
    Product,
    Referral,
    User,
    utc_now,
)
from ..state_machine import (
    CampaignEntryStatus,
    CampaignRuleType,
    CampaignStatus,
    PrizeType,
    WinnerClaimStatus,
    validate_campaign_transition,
)

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE_CAMPAIGN_WINNER = "CAMPAIGN_WINNER_NOTIFICATION"
ALGORITHM_VERSION = "CSPRNG-SHA256-V1"
CLAIM_REF_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def _ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize datetime to timezone-aware UTC for safe comparisons across DB dialects."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.now(UTC).tzinfo if hasattr(datetime, "UTC") else UTC)
    return dt.astimezone(UTC)


def generate_claim_reference() -> str:
    """Generate an opaque human-friendly claim reference (e.g. NW-7K4P9X)."""
    prefix = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(2))
    suffix = "".join(secrets.choice(CLAIM_REF_ALPHABET) for _ in range(6))
    return f"{prefix}-{suffix}"


def verify_draw_reproducibility(
    snapshot_data: list[dict[str, Any]],
    revealed_secret: str,
    snapshot_hash: str,
    prizes_data: list[dict[str, Any]],
    allow_multiple_wins: bool = False,
    algorithm_version: str = ALGORITHM_VERSION,
) -> list[dict[str, Any]]:
    """Independent verifier for the CSPRNG weighted raffle draw.

    Given only:
    1. Immutable snapshot_data (cumulative intervals)
    2. Revealed secret (committed before the draw and revealed after the draw)
    3. Snapshot SHA-256 hash
    4. Prize definitions (id, rank, winner_count)
    5. allow_multiple_wins rule
    6. algorithm_version

    Any third-party verifier can independently reproduce the exact sequence of winning tickets
    and user IDs without access to the database or private keys.
    """
    if algorithm_version != ALGORITHM_VERSION:
        raise ValueError(f"Unsupported algorithm version: {algorithm_version}")

    active_intervals = [dict(item) for item in snapshot_data]
    reproduced_winners: list[dict[str, Any]] = []
    excluded_user_ids: set[int] = set()

    for prize in prizes_data:
        winner_count = prize.get("winner_count", 1)
        prize_id = prize["id"]
        prize_rank = prize.get("rank", 1)

        for w_idx in range(winner_count):
            valid_pool = [i for i in active_intervals if i["user_id"] not in excluded_user_ids]
            if not valid_pool:
                break

            prefix_sums: list[int] = []
            acc = 0
            for item in valid_pool:
                acc += item["tickets"]
                prefix_sums.append(acc)

            curr_total = acc
            if curr_total <= 0:
                break

            entropy_token = f"{snapshot_hash}:{prize_id}:{prize_rank}:{w_idx}".encode()
            h = hmac.new(revealed_secret.encode(), entropy_token, hashlib.sha256).digest()
            random_int = int.from_bytes(h[:8], "big")
            winning_ticket = (random_int % curr_total) + 1

            idx = bisect_left(prefix_sums, winning_ticket)
            selected_item = valid_pool[idx]
            selected_user_id = selected_item["user_id"]

            reproduced_winners.append(
                {
                    "prize_id": prize_id,
                    "rank": prize_rank,
                    "winner_index": w_idx,
                    "user_id": selected_user_id,
                    "winning_ticket_number": winning_ticket,
                }
            )

            if not allow_multiple_wins:
                excluded_user_ids.add(selected_user_id)

    return reproduced_winners


class CampaignServiceError(Exception):
    """Domain exception raised by CampaignService."""
    pass


class ConcurrencyError(CampaignServiceError):
    """Raised when a concurrent state mutation or draw acquisition fails."""
    pass


class CampaignService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings

    # ---------------------------------------------------------------------------
    # 1. Campaign CRUD & Lifecycle Management
    # ---------------------------------------------------------------------------

    def create_campaign(
        self,
        title: str,
        starts_at: datetime,
        ends_at: datetime,
        description: str | None = None,
        banner_image_url: str | None = None,
        auto_draw_on_end: bool = True,
        allow_multiple_wins_per_user: bool = False,
        rules: list[dict[str, Any]] | None = None,
        prizes: list[dict[str, Any]] | None = None,
    ) -> Campaign:
        """Create a new campaign in DRAFT state with rules and prizes."""
        if starts_at >= ends_at:
            raise CampaignServiceError("Campaign start time must be before end time.")

        now = utc_now()
        campaign = Campaign(
            title=title.strip(),
            description=description.strip() if description else None,
            banner_image_url=banner_image_url.strip() if banner_image_url else None,
            status=CampaignStatus.DRAFT.value,
            starts_at=starts_at,
            ends_at=ends_at,
            auto_draw_on_end=auto_draw_on_end,
            allow_multiple_wins_per_user=allow_multiple_wins_per_user,
            created_at=now,
            updated_at=now,
        )
        self.db.add(campaign)
        self.db.flush()

        # Add rules
        if rules:
            for r in rules:
                rule_type = r.get("rule_type")
                if not rule_type:
                    continue
                min_spend = Decimal(str(r["min_order_amount"])) if r.get("min_order_amount") is not None else None
                tickets_awarded = int(r.get("tickets_awarded", 1))
                if tickets_awarded < 1:
                    tickets_awarded = 1
                max_tickets = int(r["max_tickets_per_user"]) if r.get("max_tickets_per_user") else None

                c_rule = CampaignRule(
                    campaign_id=campaign.id,
                    rule_type=rule_type,
                    min_order_amount=min_spend,
                    tickets_awarded=tickets_awarded,
                    max_tickets_per_user=max_tickets,
                    is_active=r.get("is_active", True),
                    created_at=now,
                )
                self.db.add(c_rule)

        # Add prizes with immutable snapshots
        if prizes:
            for idx, p in enumerate(prizes):
                prize_type = p.get("prize_type", PrizeType.PRODUCT.value)
                product_id = p.get("product_id")
                winner_count = max(1, int(p.get("winner_count", 1)))
                rank = int(p.get("rank", idx + 1))

                prize_title = p.get("prize_title", "").strip()
                prize_desc = p.get("prize_description")
                prize_img = p.get("prize_image_url")

                # If Store Product, populate snapshots from existing product catalog
                if prize_type == PrizeType.PRODUCT.value and product_id:
                    prod = self.db.get(Product, product_id)
                    if prod:
                        prize_title = prize_title or prod.display_name or prod.name
                        prize_img = prize_img or prod.broadcast_image_url
                        prize_desc = prize_desc or prod.description

                if not prize_title:
                    prize_title = f"Prize Tier #{rank}"

                c_prize = CampaignPrize(
                    campaign_id=campaign.id,
                    rank=rank,
                    prize_type=prize_type,
                    product_id=product_id,
                    prize_title=prize_title,
                    prize_description=prize_desc,
                    prize_image_url=prize_img,
                    winner_count=winner_count,
                    created_at=now,
                )
                self.db.add(c_prize)

        self.db.commit()
        return campaign

    def activate_campaign(self, campaign_id: int) -> Campaign:
        """Activate a DRAFT campaign after validating rules and prizes."""
        campaign = self.db.get(Campaign, campaign_id)
        if not campaign:
            raise CampaignServiceError(f"Campaign {campaign_id} not found.")

        # Validation
        if not campaign.rules:
            raise CampaignServiceError("Cannot activate campaign: at least one qualification rule is required.")
        if not campaign.prizes:
            raise CampaignServiceError("Cannot activate campaign: at least one prize tier is required.")

        now = utc_now()
        c_ends = _ensure_utc(campaign.ends_at)
        c_starts = _ensure_utc(campaign.starts_at)
        if c_ends and now > c_ends:
            raise CampaignServiceError("Cannot activate campaign: end date has already passed.")

        target_status = CampaignStatus.ACTIVE if c_starts and now >= c_starts else CampaignStatus.SCHEDULED
        validate_campaign_transition(campaign.status, target_status)

        campaign.status = target_status.value
        campaign.updated_at = now
        self.db.commit()
        return campaign

    def cancel_campaign(self, campaign_id: int) -> Campaign:
        """Cancel an active or scheduled campaign."""
        campaign = self.db.get(Campaign, campaign_id)
        if not campaign:
            raise CampaignServiceError(f"Campaign {campaign_id} not found.")

        validate_campaign_transition(campaign.status, CampaignStatus.CANCELLED)
        campaign.status = CampaignStatus.CANCELLED.value
        campaign.updated_at = utc_now()
        self.db.commit()
        return campaign

    def list_campaigns(
        self,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Campaign], int]:
        """List campaigns with pagination and optional status filter."""
        stmt = select(Campaign)
        if status:
            stmt = stmt.where(Campaign.status == status)
        stmt = stmt.order_by(Campaign.created_at.desc())

        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        offset = (page - 1) * page_size
        items = list(self.db.scalars(stmt.offset(offset).limit(page_size)))
        return items, total

    def get_campaign(self, campaign_id: int) -> Campaign | None:
        """Get single campaign with related entities."""
        return self.db.get(Campaign, campaign_id)

    def get_campaign_stats(self, campaign_id: int) -> dict[str, Any]:
        """Retrieve aggregated KPI statistics for a campaign."""
        total_tickets = self.db.scalar(
            select(func.coalesce(func.sum(CampaignParticipant.total_tickets), 0)).where(
                CampaignParticipant.campaign_id == campaign_id
            )
        ) or 0

        participants_count = self.db.scalar(
            select(func.count(CampaignParticipant.id)).where(
                CampaignParticipant.campaign_id == campaign_id,
                CampaignParticipant.total_tickets > 0,
            )
        ) or 0

        winners_count = self.db.scalar(
            select(func.count(CampaignWinner.id)).where(
                CampaignWinner.campaign_id == campaign_id
            )
        ) or 0

        pending_claims = self.db.scalar(
            select(func.count(CampaignWinner.id)).where(
                CampaignWinner.campaign_id == campaign_id,
                CampaignWinner.fulfillment_status == WinnerClaimStatus.PENDING_CLAIM.value,
            )
        ) or 0

        return {
            "campaign_id": campaign_id,
            "total_tickets": int(total_tickets),
            "eligible_participants_count": int(participants_count),
            "winners_count": int(winners_count),
            "pending_claims_count": int(pending_claims),
        }

    # ---------------------------------------------------------------------------
    # 2. Event Qualification & Ticket Ledger Mechanics
    # ---------------------------------------------------------------------------

    def _get_active_campaigns_for_time(self, event_time: datetime) -> list[Campaign]:
        """Find campaigns that are ACTIVE and whose date window covers event_time."""
        ev_time = _ensure_utc(event_time)
        candidates = list(
            self.db.scalars(
                select(Campaign).where(Campaign.status == CampaignStatus.ACTIVE.value)
            )
        )
        active: list[Campaign] = []
        for c in candidates:
            c_start = _ensure_utc(c.starts_at)
            c_end = _ensure_utc(c.ends_at)
            if c_start and c_end and ev_time and c_start <= ev_time <= c_end:
                active.append(c)
        return active

    def process_order_fulfilled(self, order: Order) -> list[CampaignEntry]:
        """Evaluate ANY_PURCHASE and per-order MIN_SPEND rules when an order is fulfilled.

        Additive semantics: Both rules trigger if criteria are met on a single order.
        Idempotent: Database composite uniqueness prevents duplicate entries.
        """
        if not order or not order.user_id:
            return []

        now = utc_now()
        event_time = order.fulfilled_at or order.created_at or now
        active_campaigns = self._get_active_campaigns_for_time(event_time)
        if not active_campaigns:
            return []

        order_amount = Decimal(str(order.customer_amount or order.customer_price or 0))
        created_entries: list[CampaignEntry] = []

        for camp in active_campaigns:
            for rule in camp.rules:
                if not rule.is_active:
                    continue

                awarded_tickets = 0
                reason = ""

                if rule.rule_type == CampaignRuleType.ANY_PURCHASE.value:
                    awarded_tickets = rule.tickets_awarded
                    reason = f"Fulfilled order #{order.id}"
                elif rule.rule_type == CampaignRuleType.MIN_SPEND.value:
                    min_spend = rule.min_order_amount or Decimal("0")
                    if order_amount >= min_spend:
                        awarded_tickets = rule.tickets_awarded
                        reason = f"Order #{order.id} spend {order_amount} >= {min_spend}"

                if awarded_tickets > 0:
                    entry = self._record_ticket_award(
                        campaign_id=camp.id,
                        user_id=order.user_id,
                        rule_id=rule.id,
                        tickets_count=awarded_tickets,
                        source_type="ORDER",
                        source_id=str(order.id),
                        reason=reason,
                        max_cap=rule.max_tickets_per_user,
                    )
                    if entry:
                        created_entries.append(entry)

        return created_entries

    def process_order_voided(self, order: Order, void_reason: str = "ORDER_REFUNDED") -> int:
        """Void entries awarded by an order if refunded or cancelled before the draw."""
        entries = list(
            self.db.scalars(
                select(CampaignEntry).where(
                    CampaignEntry.source_type == "ORDER",
                    CampaignEntry.source_id == str(order.id),
                    CampaignEntry.status == CampaignEntryStatus.ACTIVE.value,
                )
            )
        )
        if not entries:
            return 0

        voided_count = 0
        now = utc_now()

        for entry in entries:
            camp = self.db.get(Campaign, entry.campaign_id)
            if not camp or camp.status in {CampaignStatus.DRAWING.value, CampaignStatus.DRAWN.value}:
                # Freeze invariant: Once the draw has started or finished, historical entries cannot be voided
                continue

            entry.status = CampaignEntryStatus.VOIDED.value
            entry.voided_at = now
            entry.void_reason = void_reason

            # Atomically decrement participant aggregate
            part = self.db.scalar(
                select(CampaignParticipant)
                .where(
                    CampaignParticipant.campaign_id == entry.campaign_id,
                    CampaignParticipant.user_id == entry.user_id,
                )
                .with_for_update()
            )
            if part:
                part.total_tickets = max(0, part.total_tickets - entry.tickets_count)

            voided_count += 1

        self.db.commit()
        return voided_count

    def process_referral_registered(self, referral: Referral) -> list[CampaignEntry]:
        """Award tickets to referrer when a new referee joins through their referral link."""
        now = utc_now()
        active_campaigns = self._get_active_campaigns_for_time(referral.created_at or now)
        created_entries: list[CampaignEntry] = []

        for camp in active_campaigns:
            for rule in camp.rules:
                if not rule.is_active or rule.rule_type != CampaignRuleType.REFERRAL_JOIN.value:
                    continue

                entry = self._record_ticket_award(
                    campaign_id=camp.id,
                    user_id=referral.referrer_id,
                    rule_id=rule.id,
                    tickets_count=rule.tickets_awarded,
                    source_type="REFERRAL",
                    source_id=f"join_{referral.id}",
                    reason=f"Referee #{referral.referee_id} joined via invite link",
                    max_cap=rule.max_tickets_per_user,
                )
                if entry:
                    created_entries.append(entry)

        return created_entries

    def process_referral_purchased(self, referral: Referral, order: Order) -> list[CampaignEntry]:
        """Award tickets to referrer when referee completes a purchase."""
        now = utc_now()
        event_time = order.fulfilled_at or order.created_at or now
        active_campaigns = self._get_active_campaigns_for_time(event_time)
        created_entries: list[CampaignEntry] = []

        for camp in active_campaigns:
            for rule in camp.rules:
                if not rule.is_active or rule.rule_type != CampaignRuleType.REFERRAL_PURCHASE.value:
                    continue

                entry = self._record_ticket_award(
                    campaign_id=camp.id,
                    user_id=referral.referrer_id,
                    rule_id=rule.id,
                    tickets_count=rule.tickets_awarded,
                    source_type="REFERRAL",
                    source_id=f"purchase_{referral.id}_{order.id}",
                    reason=f"Referee #{referral.referee_id} purchased order #{order.id}",
                    max_cap=rule.max_tickets_per_user,
                )
                if entry:
                    created_entries.append(entry)

        return created_entries

    def _generate_unique_claim_reference(self) -> str:
        """Generate a guaranteed unique, human-friendly claim reference (e.g. NW-7K4P9X)."""
        for _ in range(20):
            ref = generate_claim_reference()
            existing = self.db.scalar(
                select(CampaignWinner.id).where(CampaignWinner.claim_reference == ref)
            )
            if not existing:
                return ref
        raise CampaignServiceError("Failed to generate unique claim reference after retries.")

    def _record_ticket_award(
        self,
        campaign_id: int,
        user_id: int,
        rule_id: int | None,
        tickets_count: int,
        source_type: str,
        source_id: str,
        reason: str,
        max_cap: int | None = None,
    ) -> CampaignEntry | None:
        """Idempotently insert an entry and atomically update the participant aggregate.

        Uses SAVEPOINT to handle concurrent duplicates safely without aborting the main transaction.
        Updates total_tickets via atomic database-level increment to prevent lost updates under concurrency.
        """
        now = utc_now()

        # Check existing cap if specified
        if max_cap is not None:
            user_current_tickets = self.db.scalar(
                select(func.coalesce(func.sum(CampaignEntry.tickets_count), 0)).where(
                    CampaignEntry.campaign_id == campaign_id,
                    CampaignEntry.user_id == user_id,
                    CampaignEntry.status == CampaignEntryStatus.ACTIVE.value,
                )
            ) or 0
            if user_current_tickets >= max_cap:
                return None
            if user_current_tickets + tickets_count > max_cap:
                tickets_count = max_cap - user_current_tickets

        if tickets_count <= 0:
            return None

        # Ensure participant row exists with nested savepoint to survive first-entry concurrent race
        participant = self.db.scalar(
            select(CampaignParticipant).where(
                CampaignParticipant.campaign_id == campaign_id,
                CampaignParticipant.user_id == user_id,
            )
        )
        if not participant:
            try:
                with self.db.begin_nested():
                    new_part = CampaignParticipant(
                        campaign_id=campaign_id,
                        user_id=user_id,
                        total_tickets=0,
                        last_ticket_at=now,
                    )
                    self.db.add(new_part)
                    self.db.flush()
            except IntegrityError:
                # Another concurrent transaction created the participant row first
                pass

        entry = CampaignEntry(
            campaign_id=campaign_id,
            user_id=user_id,
            rule_id=rule_id,
            tickets_count=tickets_count,
            source_type=source_type,
            source_id=str(source_id),
            reason=reason,
            status=CampaignEntryStatus.ACTIVE.value,
            created_at=now,
        )

        try:
            # Nested savepoint prevents duplicate key crash from breaking outer payment transaction
            with self.db.begin_nested():
                self.db.add(entry)
                self.db.flush()
                # Atomic database-level ticket addition: avoids lost updates under concurrency
                self.db.execute(
                    update(CampaignParticipant)
                    .where(
                        CampaignParticipant.campaign_id == campaign_id,
                        CampaignParticipant.user_id == user_id,
                    )
                    .values(
                        total_tickets=CampaignParticipant.total_tickets + tickets_count,
                        last_ticket_at=now,
                    )
                )
                self.db.flush()
            return entry
        except IntegrityError:
            # Duplicate entry detected by uq_campaign_entries_source_rule - safely ignore
            logger.info(
                "Idempotency hit: CampaignEntry (%s, %s, %s, %s) already exists.",
                campaign_id,
                source_type,
                source_id,
                rule_id,
            )
            return None

    # ---------------------------------------------------------------------------
    # 3. Participants & Intelligence Queries
    # ---------------------------------------------------------------------------

    def get_participants(
        self,
        campaign_id: int,
        page: int = 1,
        page_size: int = 20,
        search: str | None = None,
    ) -> tuple[list[dict[str, Any]], int, int]:
        """Fetch paginated participants with mathematically explicit Ticket Share percentage."""
        total_tickets = self.db.scalar(
            select(func.coalesce(func.sum(CampaignParticipant.total_tickets), 0)).where(
                CampaignParticipant.campaign_id == campaign_id
            )
        ) or 0

        stmt = (
            select(CampaignParticipant, User)
            .join(User, CampaignParticipant.user_id == User.id)
            .where(
                CampaignParticipant.campaign_id == campaign_id,
                CampaignParticipant.total_tickets > 0,
            )
        )

        if search:
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                (User.first_name.ilike(term))
                | (User.username.ilike(term))
                | (User.telegram_user_id.cast(String).ilike(term))
            )

        stmt = stmt.order_by(CampaignParticipant.total_tickets.desc(), CampaignParticipant.last_ticket_at.asc())
        total_count = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0

        offset = (page - 1) * page_size
        rows = list(self.db.execute(stmt.offset(offset).limit(page_size)))

        items: list[dict[str, Any]] = []
        for part, u in rows:
            share_pct = (part.total_tickets / total_tickets * 100.0) if total_tickets > 0 else 0.0
            items.append(
                {
                    "user_id": u.id,
                    "telegram_user_id": u.telegram_user_id,
                    "first_name": u.first_name,
                    "username": u.username,
                    "total_tickets": part.total_tickets,
                    "ticket_share_percent": round(share_pct, 2),
                    "last_ticket_at": part.last_ticket_at,
                }
            )

        return items, total_count, int(total_tickets)

    def get_participant_entries(self, campaign_id: int, user_id: int) -> list[CampaignEntry]:
        """Retrieve audit ledger breakdown of all ticket awards for a participant."""
        return list(
            self.db.scalars(
                select(CampaignEntry)
                .where(
                    CampaignEntry.campaign_id == campaign_id,
                    CampaignEntry.user_id == user_id,
                )
                .order_by(CampaignEntry.created_at.desc())
            )
        )

    # ---------------------------------------------------------------------------
    # 4. Simulation Sandbox (Requirement 26)
    # ---------------------------------------------------------------------------

    def simulate_draw(self, campaign_id: int) -> dict[str, Any]:
        """Run an in-memory simulation of the draw without persisting winners or altering state."""
        campaign = self.db.get(Campaign, campaign_id)
        if not campaign:
            raise CampaignServiceError(f"Campaign {campaign_id} not found.")

        # Build in-memory intervals
        intervals, total_tickets = self._build_cumulative_intervals(campaign_id)
        if total_tickets == 0 or not intervals:
            return {"simulated_winners": [], "total_tickets": 0, "total_participants": 0}

        prizes = list(
            self.db.scalars(
                select(CampaignPrize)
                .where(CampaignPrize.campaign_id == campaign_id)
                .order_by(CampaignPrize.rank.asc())
            )
        )

        sim_secret = secrets.token_hex(32)
        winners_list = self._select_winners_in_memory(
            intervals=intervals,
            total_tickets=total_tickets,
            prizes=prizes,
            draw_secret=sim_secret,
            snapshot_hash="SIMULATION_SNAPSHOT_HASH",
            allow_multiple_wins=campaign.allow_multiple_wins_per_user,
        )

        return {
            "simulation": True,
            "total_tickets": total_tickets,
            "total_participants": len(intervals),
            "simulated_winners": winners_list,
        }

    # ---------------------------------------------------------------------------
    # 5. Cryptographically Fair Auditable Draw Engine (Commit/Reveal)
    # ---------------------------------------------------------------------------

    def _build_cumulative_intervals(self, campaign_id: int) -> tuple[list[dict[str, Any]], int]:
        """Query active participants and build cumulative ticket intervals deterministically.

        Sorted strictly by user_id ASC.
        Interval for user i: [start_ticket, end_ticket] inclusive.
        """
        participants = list(
            self.db.scalars(
                select(CampaignParticipant)
                .where(
                    CampaignParticipant.campaign_id == campaign_id,
                    CampaignParticipant.total_tickets > 0,
                )
                .order_by(CampaignParticipant.user_id.asc())
            )
        )

        intervals: list[dict[str, Any]] = []
        current_ticket = 1

        for p in participants:
            start = current_ticket
            end = current_ticket + p.total_tickets - 1
            intervals.append(
                {
                    "user_id": p.user_id,
                    "tickets": p.total_tickets,
                    "start": start,
                    "end": end,
                }
            )
            current_ticket = end + 1

        total_tickets = current_ticket - 1
        return intervals, total_tickets

    def _select_winners_in_memory(
        self,
        intervals: list[dict[str, Any]],
        total_tickets: int,
        prizes: list[CampaignPrize],
        draw_secret: str,
        snapshot_hash: str,
        allow_multiple_wins: bool,
    ) -> list[dict[str, Any]]:
        """Core weighted selection algorithm using binary search over prefix weights.

        Uses HMAC-SHA256(draw_secret, entropy) for deterministic and reproducible selection.
        """
        active_intervals = [dict(item) for item in intervals]
        winners: list[dict[str, Any]] = []
        excluded_user_ids: set[int] = set()

        for prize in prizes:
            for w_idx in range(prize.winner_count):
                # Filter out excluded users if multiple wins are not allowed
                valid_pool = [i for i in active_intervals if i["user_id"] not in excluded_user_ids]
                if not valid_pool:
                    break

                # Re-index prefix sums
                prefix_sums: list[int] = []
                acc = 0
                for item in valid_pool:
                    acc += item["tickets"]
                    prefix_sums.append(acc)

                curr_total = acc
                if curr_total <= 0:
                    break

                # Deterministic HMAC derivation
                entropy_token = f"{snapshot_hash}:{prize.id}:{prize.rank}:{w_idx}".encode()
                h = hmac.new(draw_secret.encode(), entropy_token, hashlib.sha256).digest()
                random_int = int.from_bytes(h[:8], "big")
                winning_ticket = (random_int % curr_total) + 1

                # Binary search over prefix sums: O(log N)
                idx = bisect_left(prefix_sums, winning_ticket)
                selected_item = valid_pool[idx]
                selected_user_id = selected_item["user_id"]

                user = self.db.get(User, selected_user_id)

                winners.append(
                    {
                        "prize_id": prize.id,
                        "prize_title": prize.prize_title,
                        "prize_type": prize.prize_type,
                        "rank": prize.rank,
                        "user_id": selected_user_id,
                        "username": user.username if user else None,
                        "first_name": user.first_name if user else "Winner",
                        "telegram_user_id": user.telegram_user_id if user else None,
                        "winning_ticket_number": winning_ticket,
                    }
                )

                if not allow_multiple_wins:
                    excluded_user_ids.add(selected_user_id)

        return winners

    def execute_draw(self, campaign_id: int, triggered_by: str = "SYSTEM") -> dict[str, Any]:
        """Execute the auditable weighted draw with concurrency lock and commit/reveal mechanism.

        1. Concurrency Lock: Atomically transitions campaign to DRAWING.
        2. Freeze Snapshot: Creates campaign_draw_snapshots row with SHA-256 hash.
        3. Cryptographic Commit: Stores commit_hash with revealed_secret=NULL.
        4. Selection: Weighted binary search.
        5. Atomic Finalization & Reveal: Persists winners, reveals secret, and queues notifications.
        """
        now = utc_now()

        # Step 1: Concurrency Protection via Atomic Row Transition
        stmt = (
            update(Campaign)
            .where(
                Campaign.id == campaign_id,
                Campaign.status.in_([CampaignStatus.ACTIVE.value, CampaignStatus.ENDED.value]),
            )
            .values(status=CampaignStatus.DRAWING.value, updated_at=now)
        )
        res = self.db.execute(stmt)
        if res.rowcount == 0:
            raise ConcurrencyError(
                f"Cannot execute draw for campaign {campaign_id}: Campaign is already drawing or not in a drawable state."
            )
        self.db.commit()  # Lock acquired successfully

        try:
            campaign = self.db.get(Campaign, campaign_id)
            if not campaign:
                raise CampaignServiceError(f"Campaign {campaign_id} not found.")

            # Step 2: Build intervals and freeze immutable snapshot
            intervals, total_tickets = self._build_cumulative_intervals(campaign_id)
            if total_tickets == 0 or not intervals:
                raise CampaignServiceError("Cannot execute draw: no eligible tickets found in campaign.")

            prizes = list(
                self.db.scalars(
                    select(CampaignPrize)
                    .where(CampaignPrize.campaign_id == campaign_id)
                    .order_by(CampaignPrize.rank.asc())
                )
            )
            if not prizes:
                raise CampaignServiceError("Cannot execute draw: campaign has no configured prizes.")

            # Canonical snapshot data & hash
            canonical_json = json.dumps(intervals, sort_keys=True)
            snapshot_hash = hashlib.sha256(canonical_json.encode()).hexdigest()

            snapshot = CampaignDrawSnapshot(
                campaign_id=campaign_id,
                total_eligible_participants=len(intervals),
                total_active_tickets=total_tickets,
                snapshot_hash=snapshot_hash,
                snapshot_data=intervals,
                created_at=now,
            )
            self.db.add(snapshot)
            self.db.flush()

            # Step 3: Cryptographic Commitment Phase
            draw_secret = secrets.token_hex(32)  # 256-bit cryptographically secure secret
            commit_payload = f"{campaign_id}:{snapshot_hash}:{draw_secret}:{ALGORITHM_VERSION}".encode()
            commit_hash = hashlib.sha256(commit_payload).hexdigest()

            draw_record = CampaignDraw(
                campaign_id=campaign_id,
                snapshot_id=snapshot.id,
                status="DRAWING",
                algorithm_version=ALGORITHM_VERSION,
                commit_hash=commit_hash,
                revealed_secret=None,  # Unrevealed until winners are determined
                executed_at=now,
                triggered_by=triggered_by,
                draw_metadata={
                    "total_eligible_participants": len(intervals),
                    "total_active_tickets": total_tickets,
                    "prizes_count": len(prizes),
                    "allow_multiple_wins": campaign.allow_multiple_wins_per_user,
                },
                created_at=now,
            )
            self.db.add(draw_record)
            self.db.flush()

            # Step 4: Execute Weighted Selection
            winners_data = self._select_winners_in_memory(
                intervals=intervals,
                total_tickets=total_tickets,
                prizes=prizes,
                draw_secret=draw_secret,
                snapshot_hash=snapshot_hash,
                allow_multiple_wins=campaign.allow_multiple_wins_per_user,
            )

            # Step 5: Atomic Winner Persistence & Secret Reveal
            created_winners: list[CampaignWinner] = []
            for w in winners_data:
                claim_ref = self._generate_unique_claim_reference()
                w["claim_reference"] = claim_ref

                winner = CampaignWinner(
                    draw_id=draw_record.id,
                    campaign_id=campaign_id,
                    user_id=w["user_id"],
                    prize_id=w["prize_id"],
                    winning_ticket_number=w["winning_ticket_number"],
                    claim_reference=claim_ref,
                    fulfillment_status=WinnerClaimStatus.PENDING_CLAIM.value,
                    created_at=now,
                    updated_at=now,
                )
                self.db.add(winner)
                self.db.flush()
                w["winner_id"] = winner.id
                created_winners.append(winner)

                # Outbox notification for winner
                user_record = self.db.get(User, w["user_id"])
                if user_record:
                    idempotency_key = f"campaign:{campaign_id}:winner:{winner.id}"
                    prize_record = self.db.get(CampaignPrize, w["prize_id"])
                    payload = {
                        "campaign_id": campaign_id,
                        "campaign_title": campaign.title,
                        "winner_id": winner.id,
                        "prize_title": prize_record.prize_title if prize_record else "Prize",
                        "prize_image_url": prize_record.prize_image_url if prize_record else None,
                        "claim_reference": claim_ref,
                        "user_first_name": user_record.first_name or "Valued Customer",
                    }
                    notif = NotificationDelivery(
                        notification_type=NOTIFICATION_TYPE_CAMPAIGN_WINNER,
                        channel="telegram",
                        recipient=str(user_record.telegram_user_id),
                        status="PENDING",
                        idempotency_key=idempotency_key,
                        payload=payload,
                        created_at=now,
                    )
                    self.db.add(notif)

            # Reveal Secret and Mark Draw Complete
            draw_record.status = "COMPLETED"
            draw_record.revealed_secret = draw_secret
            campaign.status = CampaignStatus.DRAWN.value
            campaign.updated_at = now

            self.db.commit()

            return {
                "draw_id": draw_record.id,
                "campaign_id": campaign_id,
                "status": "COMPLETED",
                "total_tickets": total_tickets,
                "total_participants": len(intervals),
                "commit_hash": commit_hash,
                "revealed_secret": draw_secret,
                "snapshot_hash": snapshot_hash,
                "algorithm_version": ALGORITHM_VERSION,
                "winners": winners_data,
            }

        except Exception as exc:
            self.db.rollback()
            # If draw failed, return campaign to ENDED state so it can be re-evaluated
            logger.exception("Failed to execute campaign draw for campaign %s: %s", campaign_id, exc)
            try:
                self.db.execute(
                    update(Campaign)
                    .where(Campaign.id == campaign_id)
                    .values(status=CampaignStatus.ENDED.value, updated_at=utc_now())
                )
                self.db.commit()
            except Exception:
                pass
            raise exc

    # ---------------------------------------------------------------------------
    # 6. Winner Claim Management (Manual Support Flow)
    # ---------------------------------------------------------------------------

    def update_winner_claim(
        self,
        winner_id: int,
        target_status: str,
        admin_notes: str | None = None,
    ) -> CampaignWinner:
        """Update claim lifecycle status of a winning prize (PENDING_CLAIM -> CONTACTED -> CLAIMED | CANCELLED)."""
        winner = self.db.get(CampaignWinner, winner_id)
        if not winner:
            raise CampaignServiceError(f"Winner record {winner_id} not found.")

        if target_status not in {
            WinnerClaimStatus.PENDING_CLAIM.value,
            WinnerClaimStatus.CONTACTED.value,
            WinnerClaimStatus.CLAIMED.value,
            WinnerClaimStatus.CANCELLED.value,
        }:
            raise CampaignServiceError(f"Invalid claim status: {target_status}")

        now = utc_now()
        winner.fulfillment_status = target_status
        if admin_notes is not None:
            winner.admin_notes = admin_notes.strip() if admin_notes else None

        if target_status == WinnerClaimStatus.CLAIMED.value and not winner.claimed_at:
            winner.claimed_at = now
        elif target_status != WinnerClaimStatus.CLAIMED.value:
            winner.claimed_at = None

        winner.updated_at = now
        self.db.commit()
        return winner

    def get_campaign_winners(self, campaign_id: int) -> list[dict[str, Any]]:
        """Fetch all winners for a campaign with details and notification status."""
        stmt = (
            select(CampaignWinner, User, CampaignPrize)
            .join(User, CampaignWinner.user_id == User.id)
            .join(CampaignPrize, CampaignWinner.prize_id == CampaignPrize.id)
            .where(CampaignWinner.campaign_id == campaign_id)
            .order_by(CampaignPrize.rank.asc(), CampaignWinner.id.asc())
        )
        rows = list(self.db.execute(stmt))
        results: list[dict[str, Any]] = []

        for win, u, p in rows:
            # Check notification status from outbox
            idempotency_key = f"campaign:{campaign_id}:winner:{win.id}"
            notif = self.db.scalar(
                select(NotificationDelivery).where(NotificationDelivery.idempotency_key == idempotency_key)
            )

            results.append(
                {
                    "id": win.id,
                    "draw_id": win.draw_id,
                    "campaign_id": win.campaign_id,
                    "user_id": win.user_id,
                    "username": u.username,
                    "first_name": u.first_name,
                    "telegram_user_id": u.telegram_user_id,
                    "prize_id": p.id,
                    "prize_title": p.prize_title,
                    "prize_type": p.prize_type,
                    "prize_image_url": p.prize_image_url,
                    "rank": p.rank,
                    "winning_ticket_number": win.winning_ticket_number,
                    "claim_reference": win.claim_reference,
                    "fulfillment_status": win.fulfillment_status,
                    "notification_status": notif.status if notif else "UNKNOWN",
                    "notified_at": notif.sent_at if notif else win.notified_at,
                    "claimed_at": win.claimed_at,
                    "admin_notes": win.admin_notes,
                    "created_at": win.created_at,
                }
            )

        return results

    # ---------------------------------------------------------------------------
    # 7. Customer API Query
    # ---------------------------------------------------------------------------

    def get_customer_active_campaign(self, user_id: int | None = None) -> dict[str, Any] | None:
        """Retrieve current active campaign details and user's ticket balance & share for customer Mini App."""
        now = utc_now()
        campaign = self.db.scalar(
            select(Campaign)
            .where(
                Campaign.status == CampaignStatus.ACTIVE.value,
                Campaign.starts_at <= now,
                Campaign.ends_at >= now,
            )
            .order_by(Campaign.ends_at.asc())
        )
        if not campaign:
            return None

        # Prizes preview
        prizes = list(
            self.db.scalars(
                select(CampaignPrize)
                .where(CampaignPrize.campaign_id == campaign.id)
                .order_by(CampaignPrize.rank.asc())
            )
        )

        user_tickets = 0
        ticket_share = 0.0
        total_tickets = self.db.scalar(
            select(func.coalesce(func.sum(CampaignParticipant.total_tickets), 0)).where(
                CampaignParticipant.campaign_id == campaign.id
            )
        ) or 0

        if user_id:
            user_part = self.db.scalar(
                select(CampaignParticipant).where(
                    CampaignParticipant.campaign_id == campaign.id,
                    CampaignParticipant.user_id == user_id,
                )
            )
            if user_part:
                user_tickets = user_part.total_tickets
                if total_tickets > 0:
                    ticket_share = round((user_tickets / total_tickets) * 100.0, 1)

        # Rules checklist
        rules = list(
            self.db.scalars(
                select(CampaignRule).where(
                    CampaignRule.campaign_id == campaign.id,
                    CampaignRule.is_active == True,
                )
            )
        )

        return {
            "id": campaign.id,
            "title": campaign.title,
            "description": campaign.description,
            "banner_image_url": campaign.banner_image_url,
            "starts_at": campaign.starts_at,
            "ends_at": campaign.ends_at,
            "remaining_seconds": max(0, int((campaign.ends_at - now).total_seconds())),
            "user_tickets": user_tickets,
            "ticket_share_percent": ticket_share,
            "total_campaign_tickets": int(total_tickets),
            "prizes": [
                {
                    "rank": p.rank,
                    "prize_type": p.prize_type,
                    "prize_title": p.prize_title,
                    "prize_description": p.prize_description,
                    "prize_image_url": p.prize_image_url,
                    "winner_count": p.winner_count,
                }
                for p in prizes
            ],
            "rules": [
                {
                    "rule_type": r.rule_type,
                    "tickets_awarded": r.tickets_awarded,
                    "min_order_amount": float(r.min_order_amount) if r.min_order_amount else None,
                }
                for r in rules
            ],
        }

    # Alias for customer API consistency
    get_active_campaign_for_customer = get_customer_active_campaign

    # ---------------------------------------------------------------------------
    # 8. Background Synchronization (for app/jobs.py)
    # ---------------------------------------------------------------------------

    def sync_campaign_lifecycle(self) -> None:
        """Periodic background job: activates scheduled campaigns, ends expired ones, and triggers auto-draw."""
        now = utc_now()

        # 1. Activate scheduled campaigns whose start time has arrived
        scheduled = list(
            self.db.scalars(
                select(Campaign).where(Campaign.status == CampaignStatus.SCHEDULED.value)
            )
        )
        for c in scheduled:
            c_start = _ensure_utc(c.starts_at)
            c_end = _ensure_utc(c.ends_at)
            if c_start and c_end and c_start <= now < c_end:
                c.status = CampaignStatus.ACTIVE.value
                c.updated_at = now
                logger.info("Campaign %s activated automatically.", c.id)

        # 2. Mark ended campaigns whose ends_at has passed
        active_expired = list(
            self.db.scalars(
                select(Campaign).where(Campaign.status == CampaignStatus.ACTIVE.value)
            )
        )
        for c in active_expired:
            c_end = _ensure_utc(c.ends_at)
            if c_end and c_end <= now:
                c.status = CampaignStatus.ENDED.value
                c.updated_at = now
                logger.info("Campaign %s ended.", c.id)

        self.db.commit()

        # 3. Auto-draw for ended campaigns with auto_draw_on_end=True
        pending_draws = list(
            self.db.scalars(
                select(Campaign).where(
                    Campaign.status == CampaignStatus.ENDED.value,
                    Campaign.auto_draw_on_end == True,
                )
            )
        )
        for c in pending_draws:
            try:
                # Check if draw already exists
                if not c.draw:
                    logger.info("Triggering automatic draw for campaign %s...", c.id)
                    self.execute_draw(c.id, triggered_by="AUTO_WORKER")
            except Exception:
                logger.exception("Failed auto-draw for campaign %s", c.id)


async def deliver_pending_campaign_winner_notifications(
    db: Session,
    sender: Any,
    settings: Settings,
) -> int:
    """Deliver pending winner notifications via Telegram client outbox worker."""
    if sender is None:
        return 0

    now = utc_now()
    stale_threshold = now - timedelta(minutes=5)

    candidate_ids = list(
        db.scalars(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_CAMPAIGN_WINNER,
                NotificationDelivery.channel == "telegram",
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < 5,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < 5,
                    ),
                ),
            )
            .limit(50)
        )
    )

    if not candidate_ids:
        return 0

    delivered_count = 0
    for delivery_id in candidate_ids:
        claim_result = db.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.id == delivery_id,
                or_(
                    and_(
                        NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                        NotificationDelivery.attempts < 5,
                    ),
                    and_(
                        NotificationDelivery.status == "SENDING",
                        NotificationDelivery.sending_started_at < stale_threshold,
                        NotificationDelivery.attempts < 5,
                    ),
                ),
            )
            .values(
                status="SENDING",
                sending_started_at=now,
                attempts=NotificationDelivery.attempts + 1,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()

        if claim_result.rowcount == 0:
            continue

        delivery = db.get(NotificationDelivery, delivery_id)
        if not delivery:
            continue

        try:
            recipient_id = int(delivery.recipient)
            payload = delivery.payload or {}
            campaign_title = html.escape(str(payload.get("campaign_title") or "العرض الترويجي"))
            prize_title = html.escape(str(payload.get("prize_title") or "الجائزة"))
            prize_image_url = payload.get("prize_image_url")
            winner_id = payload.get("winner_id")

            claim_reference = html.escape(str(payload.get("claim_reference") or ""))

            message_text = (
                f"🎉 <b>تهانينا للفائز! / Congratulations!</b>\n\n"
                f"لقد فزت في سحب حملة \"<b>{campaign_title}</b>\"! 🏆\n"
                f"You are one of the winners of \"<b>{campaign_title}</b>\"! 🏆\n\n"
                f"🎁 <b>الجائزة / Prize:</b>\n"
                f"{prize_title}\n\n"
                f"🔖 <b>مرجع الاستلام / Claim Reference:</b>\n"
                f"<code>{claim_reference}</code>\n\n"
                f"يرجى التواصل مع فريق الدعم لاستلام جائزتك وتقديم كود الاستلام.\n"
                f"Please contact our support team to claim your prize using your claim reference."
            )

            sent_ok = False
            if prize_image_url and isinstance(prize_image_url, str) and prize_image_url.startswith("http"):
                try:
                    await asyncio.to_thread(
                        sender.send_photo,
                        recipient_id,
                        prize_image_url,
                        caption=message_text,
                    )
                    sent_ok = True
                except Exception as photo_err:
                    logger.warning("Failed to send winner photo, falling back to text: %s", photo_err)

            if not sent_ok:
                await asyncio.to_thread(
                    sender.send_message,
                    recipient_id,
                    message_text,
                )

            delivery.status = "SENT"
            delivery.sent_at = utc_now()
            if winner_id:
                winner = db.get(CampaignWinner, winner_id)
                if winner and not winner.notified_at:
                    winner.notified_at = utc_now()
            db.commit()
            delivered_count += 1

        except Exception as exc:
            logger.exception("Failed to deliver campaign winner notification %s", delivery_id)
            delivery.status = "FAILED"
            delivery.last_error = str(exc)[:1000]
            db.commit()

    return delivered_count
