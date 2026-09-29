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
from ..i18n import resolve_lang, t_campaign_winner_notification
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

# Phase 2: Stage 2 watchdog constants
# Grace period (in seconds) before a DRAWING draw is considered abandoned.
# Applies to both draws where Stage 2 never started (stage2_started_at IS NULL)
# and draws where a prior Stage 2 attempt was registered but did not complete.
CAMPAIGN_DRAW_STAGE2_STALE_SECONDS: int = 60

# Maximum Stage 2 execution attempts before the draw is permanently marked FAILED
# and the parent campaign is transitioned from DRAWING → ENDED.
CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS: int = 3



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
        winner_broadcast_enabled: bool = False,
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
            winner_broadcast_enabled=winner_broadcast_enabled,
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

    def update_campaign(
        self,
        campaign_id: int,
        title: str | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        description: str | None = None,
        banner_image_url: str | None = None,
        auto_draw_on_end: bool | None = None,
        allow_multiple_wins_per_user: bool | None = None,
        winner_broadcast_enabled: bool | None = None,
        rules: list[dict[str, Any]] | None = None,
        prizes: list[dict[str, Any]] | None = None,
    ) -> Campaign:
        """Update an existing campaign in DRAFT or SCHEDULED state.

        Strict Lifecycle Invariant:
        Only campaigns in DRAFT or SCHEDULED state can be updated.
        Mutations on ACTIVE, ENDED, DRAWING, DRAWN, or CANCELLED campaigns are strictly rejected.
        """
        campaign = self.db.get(Campaign, campaign_id)
        if not campaign:
            raise CampaignServiceError(f"Campaign {campaign_id} not found.")

        if campaign.status not in {CampaignStatus.DRAFT.value, CampaignStatus.SCHEDULED.value}:
            raise CampaignServiceError(
                f"Cannot update campaign in {campaign.status} state. "
                "Only DRAFT and SCHEDULED campaigns can be modified."
            )

        new_starts = starts_at if starts_at is not None else campaign.starts_at
        new_ends = ends_at if ends_at is not None else campaign.ends_at
        if new_starts >= new_ends:
            raise CampaignServiceError("Campaign start time must be before end time.")

        now = utc_now()
        if title is not None:
            campaign.title = title.strip()
        if description is not None:
            campaign.description = description.strip() if description else None
        if banner_image_url is not None:
            campaign.banner_image_url = banner_image_url.strip() if banner_image_url else None
        if starts_at is not None:
            campaign.starts_at = starts_at
        if ends_at is not None:
            campaign.ends_at = ends_at
        if auto_draw_on_end is not None:
            campaign.auto_draw_on_end = auto_draw_on_end
        if allow_multiple_wins_per_user is not None:
            campaign.allow_multiple_wins_per_user = allow_multiple_wins_per_user
        if winner_broadcast_enabled is not None:
            campaign.winner_broadcast_enabled = winner_broadcast_enabled

        campaign.updated_at = now

        # Update rules if explicitly provided
        if rules is not None:
            campaign.rules.clear()
            self.db.flush()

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
                campaign.rules.append(c_rule)

        # Update prizes if explicitly provided
        if prizes is not None:
            campaign.prizes.clear()
            self.db.flush()

            for idx, p in enumerate(prizes):
                prize_type = p.get("prize_type", PrizeType.PRODUCT.value)
                product_id = p.get("product_id")
                winner_count = max(1, int(p.get("winner_count", 1)))
                rank = int(p.get("rank", idx + 1))

                prize_title = p.get("prize_title", "").strip() if p.get("prize_title") else ""
                prize_desc = p.get("prize_description")
                prize_img = p.get("prize_image_url")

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
                campaign.prizes.append(c_prize)

        self.db.commit()
        self.db.refresh(campaign)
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

    def process_order_voided(
        self,
        order: Order,
        void_reason: str = "ORDER_REFUNDED",
        caller_owns_commit: bool = False,
    ) -> int:
        """Void or reverse campaign entries triggered by an order refund or cancellation.

        Handles two entry categories atomically:

        1. DIRECT ORDER entries:
           source_type='ORDER', source_id=str(order.id)

        2. REFERRAL PURCHASE entries (referral ticket symmetry):
           Only when this order is the qualifying purchase for a Referral
           (Referral.qualifying_order_id == order.id).
           Reverses entries with source_id=f"purchase_{referral.id}_{order.id}".
           DOES NOT touch registration tickets (source_id=f"join_{referral.id}") —
           those are earned for a user-registration event, which is irreversible.

        Snapshot freeze boundary:
           The authoritative boundary is the physical existence of a CampaignDrawSnapshot
           row — NOT Campaign.status alone. This prevents the race between snapshot
           creation (Worker A acquiring the Campaign row lock) and an incoming refund.

           Pre-snapshot  → entry.status = VOIDED   (excluded from any future snapshot)
           Post-snapshot → entry.status = REVERSED  (snapshot immutable; disqualification
                           candidate if the entry's ticket is a winning ticket in Stage 2)

        Row-lock serialisation:
           Each campaign's row is locked with SELECT ... FOR UPDATE before checking
           the snapshot boundary. This serialises against concurrent execute_draw()
           calls that hold the same lock. After Worker B acquires the lock:
             - If Stage 1 committed  → snapshot exists → REVERSED path
             - If Stage 1 rolled back → campaign back to ENDED, no snapshot → VOIDED path
           Either outcome is deterministic; no ambiguous state is possible.

        Transaction ownership:
           caller_owns_commit=True  → flushes only; caller is responsible for commit/rollback.
                                      Use this when process_order_voided participates in a
                                      larger atomic pipeline (e.g. fulfilment refund pipeline).
           caller_owns_commit=False → self-commits on success; self-rollbacks and re-raises
                                      on exception.

        Returns:
            Number of entries whose status was changed (VOIDED + REVERSED combined).
        """
        now = utc_now()

        # ------------------------------------------------------------------
        # 1. Collect target entries
        # ------------------------------------------------------------------

        # Direct order entries: source_type=ORDER, source_id=str(order.id)
        order_entries = list(
            self.db.scalars(
                select(CampaignEntry).where(
                    CampaignEntry.source_type == "ORDER",
                    CampaignEntry.source_id == str(order.id),
                    CampaignEntry.status == CampaignEntryStatus.ACTIVE.value,
                )
            )
        )

        # Referral purchase entries: ONLY when this order is the qualifying purchase.
        # The sole authoritative join is Referral.qualifying_order_id == order.id.
        referral_entries: list[CampaignEntry] = []
        referral = self.db.scalar(
            select(Referral).where(Referral.qualifying_order_id == order.id)
        )
        if referral is not None:
            ref_source_id = f"purchase_{referral.id}_{order.id}"
            referral_entries = list(
                self.db.scalars(
                    select(CampaignEntry).where(
                        CampaignEntry.source_type == "REFERRAL",
                        CampaignEntry.source_id == ref_source_id,
                        CampaignEntry.status == CampaignEntryStatus.ACTIVE.value,
                    )
                )
            )

        all_entries = order_entries + referral_entries
        if not all_entries:
            return 0

        # ------------------------------------------------------------------
        # 2. Process each entry with per-campaign freeze check + row lock
        # ------------------------------------------------------------------
        changed_count = 0

        for entry in all_entries:
            # Acquire Campaign row lock — serialises against concurrent execute_draw()
            # which holds the same lock during its Stage 1 transaction.
            camp = self.db.scalar(
                select(Campaign)
                .where(Campaign.id == entry.campaign_id)
                .with_for_update()
            )
            if not camp:
                continue

            # Authoritative freeze boundary: physical existence of snapshot row.
            # Do NOT use Campaign.status alone — there is a real transaction window
            # between Campaign=DRAWING being committed and the snapshot being committed.
            snapshot_exists = self.db.scalar(
                select(CampaignDrawSnapshot.id)
                .where(CampaignDrawSnapshot.campaign_id == entry.campaign_id)
            ) is not None

            if snapshot_exists:
                # Post-snapshot: the frozen ticket pool cannot be mutated.
                # Mark REVERSED so Stage 2 can detect and disqualify if this ticket wins.
                entry.status = CampaignEntryStatus.REVERSED.value
                entry.voided_at = now
                entry.void_reason = f"{void_reason}_POST_SNAPSHOT"
            else:
                # Pre-snapshot: ticket is eliminated before the snapshot can include it.
                entry.status = CampaignEntryStatus.VOIDED.value
                entry.voided_at = now
                entry.void_reason = void_reason

            # Decrement live participant aggregate (floored at 0 for safety).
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

            changed_count += 1

        # ------------------------------------------------------------------
        # 3. Commit or flush according to transaction ownership contract
        # ------------------------------------------------------------------
        if caller_owns_commit:
            self.db.flush()
        else:
            try:
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        return changed_count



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

    def simulate_draw(self, campaign_id: int, iterations: int = 1) -> dict[str, Any]:
        """Run an in-memory simulation of the draw without persisting winners or altering state.

        Supports single simulation (iterations=1) or Monte Carlo frequency distribution (iterations > 1).
        """
        campaign = self.db.get(Campaign, campaign_id)
        if not campaign:
            raise CampaignServiceError(f"Campaign {campaign_id} not found.")

        # Build in-memory intervals
        intervals, total_tickets = self._build_cumulative_intervals(campaign_id)
        if total_tickets == 0 or not intervals:
            return {
                "simulation": True,
                "total_tickets": 0,
                "total_participants": 0,
                "iterations": iterations,
                "simulated_winners": [],
                "win_distribution": [],
            }

        prizes = list(
            self.db.scalars(
                select(CampaignPrize)
                .where(CampaignPrize.campaign_id == campaign_id)
                .order_by(CampaignPrize.rank.asc())
            )
        )
        if not prizes:
            return {
                "simulation": True,
                "total_tickets": total_tickets,
                "total_participants": len(intervals),
                "iterations": iterations,
                "simulated_winners": [],
                "win_distribution": [],
            }

        num_runs = max(1, min(iterations, 10000))
        win_counts: dict[int, int] = {}
        sample_winners: list[dict[str, Any]] = []

        for run_idx in range(num_runs):
            sim_secret = secrets.token_hex(32)
            winners_list = self._select_winners_in_memory(
                intervals=intervals,
                total_tickets=total_tickets,
                prizes=prizes,
                draw_secret=sim_secret,
                snapshot_hash=f"SIMULATION_HASH_{run_idx}",
                allow_multiple_wins=campaign.allow_multiple_wins_per_user,
            )
            if run_idx == 0:
                sample_winners = winners_list

            for w in winners_list:
                uid = w["user_id"]
                win_counts[uid] = win_counts.get(uid, 0) + 1

        distribution: list[dict[str, Any]] = []
        for item in intervals:
            uid = item["user_id"]
            wins = win_counts.get(uid, 0)
            u = self.db.get(User, uid)
            prob_percent = round((wins / num_runs) * 100.0, 2)
            distribution.append({
                "user_id": uid,
                "username": u.username if u else None,
                "first_name": u.first_name if u else None,
                "total_tickets": item["tickets"],
                "simulated_wins": wins,
                "win_probability_percent": prob_percent,
            })

        distribution.sort(key=lambda x: x["simulated_wins"], reverse=True)

        return {
            "simulation": True,
            "total_tickets": total_tickets,
            "total_participants": len(intervals),
            "iterations": num_runs,
            "simulated_winners": sample_winners,
            "win_distribution": distribution,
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
        """Stage 1 of the two-phase auditable draw: commitment and snapshot freeze.

        Atomically in a SINGLE transaction:
          1. Acquires a Campaign row-level lock (SELECT ... FOR UPDATE).
          2. Validates the campaign is in ACTIVE or ENDED state.
          3. Builds the effective cumulative ticket intervals from CampaignParticipant.
          4. Creates an immutable CampaignDrawSnapshot (snapshot_hash, snapshot_data).
          5. Generates a cryptographically secure 256-bit draw secret.
          6. Computes commit_hash = SHA-256(campaign_id:snapshot_hash:secret:algorithm).
          7. Persists CampaignDraw with:
               status          = 'DRAWING'
               pending_secret  = <secret>   (NOT yet revealed)
               revealed_secret = NULL
               commit_hash     = <hash>
          8. Transitions Campaign.status = DRAWING.
          9. COMMITs — making the triplet (DRAWING + Snapshot + Commitment) durable.

        Crash-safety:
          - If any step fails before COMMIT, the full rollback restores Campaign to
            its pre-draw state (ACTIVE or ENDED). No Snapshot and no CampaignDraw row
            will exist.
          - There is NO committed state where Campaign=DRAWING without a CampaignDrawSnapshot.

        Returns Stage 1 metadata only (no winners, no revealed_secret).
        Call execute_draw_stage2() with the returned draw_id to complete the draw.

        Raises:
            ConcurrencyError: if the campaign is already in DRAWING/DRAWN/CANCELLED state
                              or another worker acquired the lock first.
            CampaignServiceError: on domain violations (no tickets, no prizes, etc.)
        """
        now = utc_now()

        try:
            # ---------------------------------------------------------------
            # STAGE 1 TRANSACTION — single atomic commit covers ALL of the below
            # ---------------------------------------------------------------

            # Step 1: Acquire Campaign row lock — serialises concurrent draw attempts
            # and concurrent refund/snapshot races.
            campaign = self.db.scalar(
                select(Campaign)
                .where(Campaign.id == campaign_id)
                .with_for_update()
            )
            if not campaign:
                raise CampaignServiceError(f"Campaign {campaign_id} not found.")

            if campaign.status not in {CampaignStatus.ACTIVE.value, CampaignStatus.ENDED.value}:
                raise ConcurrencyError(
                    f"Cannot execute draw for campaign {campaign_id}: "
                    f"status is '{campaign.status}', must be ACTIVE or ENDED."
                )

            # Step 2: Build effective ticket intervals from live participant aggregates.
            # This snapshot population is immutable once committed below.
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

            # Step 3: Build immutable canonical snapshot and hash.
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
            self.db.flush()  # Assign snapshot.id without committing

            # Step 4: Generate cryptographic commitment.
            # The secret is 256-bit random; never derived from public values.
            draw_secret = secrets.token_hex(32)
            commit_payload = f"{campaign_id}:{snapshot_hash}:{draw_secret}:{ALGORITHM_VERSION}".encode()
            commit_hash = hashlib.sha256(commit_payload).hexdigest()

            # Step 5: Persist CampaignDraw with pending_secret (unrevealed).
            # revealed_secret stays NULL until Stage 2 atomically swaps them.
            draw_record = CampaignDraw(
                campaign_id=campaign_id,
                snapshot_id=snapshot.id,
                status="DRAWING",
                algorithm_version=ALGORITHM_VERSION,
                commit_hash=commit_hash,
                pending_secret=draw_secret,   # Held here until Stage 2 reveal
                revealed_secret=None,          # NULL until Stage 2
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

            # Step 6: Transition Campaign to DRAWING (unflushed — part of same commit).
            campaign.status = CampaignStatus.DRAWING.value
            campaign.updated_at = now

            # === SINGLE STAGE 1 COMMIT ===
            # After this commit the following state is durable and observable:
            #   Campaign.status  = 'DRAWING'
            #   CampaignDrawSnapshot  EXISTS  (immutable)
            #   CampaignDraw.status   = 'DRAWING'
            #   CampaignDraw.pending_secret   IS NOT NULL
            #   CampaignDraw.revealed_secret  IS NULL
            #   CampaignDraw.commit_hash      IS NOT NULL
            #
            # Stage 2 (execute_draw_stage2) must be called separately to select winners,
            # reveal the secret, and transition Campaign -> DRAWN.
            self.db.commit()

            return {
                "draw_id": draw_record.id,
                "campaign_id": campaign_id,
                "status": "DRAWING",
                "commit_hash": commit_hash,
                "snapshot_hash": snapshot_hash,
                "total_tickets": total_tickets,
                "total_participants": len(intervals),
                "algorithm_version": ALGORITHM_VERSION,
            }

        except ConcurrencyError:
            self.db.rollback()
            raise
        except IntegrityError as exc:
            self.db.rollback()
            raise ConcurrencyError(
                f"Concurrent draw collision for campaign {campaign_id}: {exc}"
            ) from exc
        except Exception as exc:
            # ROLLBACK restores Campaign to its pre-draw status.
            # No CampaignDrawSnapshot and no CampaignDraw are durably created.
            self.db.rollback()
            logger.exception("Stage 1 draw (commitment) failed for campaign %s.", campaign_id)
            raise exc

    def execute_draw_stage2(self, draw_id: int) -> dict[str, Any]:
        """Stage 2 of the two-phase auditable draw: winner selection and secret reveal.

        Prerequisite: execute_draw() (Stage 1) must have been called and committed
        successfully, leaving:
            Campaign.status         = 'DRAWING'
            CampaignDraw.status     = 'DRAWING'
            CampaignDraw.pending_secret IS NOT NULL
            CampaignDraw.revealed_secret IS NULL

        Phase 2 reliability: implements a TWO-TRANSACTION boundary pattern.

        Transaction A — Attempt Registration (committed BEFORE execution begins):
            - Acquires a row-level lock on CampaignDraw (SELECT … FOR UPDATE).
            - Idempotency check: if status == COMPLETED, returns existing results
              immediately without touching the DB further.
            - Increments stage2_attempts and sets stage2_started_at = now.
            - Commits. This record survives a crash of Transaction B.

        Transaction B — Execution (winner selection and reveal):
            - Re-acquires the row-level lock.
            - Verifies commit_hash integrity.
            - Selects winners, persists CampaignWinner rows and outbox notifications.
            - Atomic swap: pending_secret → revealed_secret; pending_secret → NULL.
            - Sets status = COMPLETED, completed_at = now.
            - Commits atomically.

        Raises:
            CampaignServiceError: if the draw record is not found, if commit_hash
                                  verification fails, or on other domain errors.
        """
        now = utc_now()

        # ------------------------------------------------------------------
        # Transaction A: Attempt Registration
        # Lock the row, check idempotency, increment counter, commit durably.
        # This survives a crash of Transaction B.
        # ------------------------------------------------------------------
        try:
            draw_record = self.db.scalar(
                select(CampaignDraw)
                .where(CampaignDraw.id == draw_id)
                .with_for_update()
            )
            if not draw_record:
                raise CampaignServiceError(f"CampaignDraw {draw_id} not found.")

            # Idempotency: if already COMPLETED, return the existing results without
            # re-executing any business logic.
            if draw_record.status == "COMPLETED":
                logger.info(
                    "stage2_idempotent_return: draw_id=%d already COMPLETED (stage2_attempts=%d)",
                    draw_id,
                    draw_record.stage2_attempts,
                )
                campaign_id = draw_record.campaign_id
                snapshot = self.db.get(CampaignDrawSnapshot, draw_record.snapshot_id)
                existing_winners = list(
                    self.db.scalars(
                        select(CampaignWinner)
                        .where(CampaignWinner.draw_id == draw_id)
                        .order_by(CampaignWinner.id.asc())
                    )
                )
                winners_data = [
                    {
                        "user_id": w.user_id,
                        "prize_id": w.prize_id,
                        "winning_ticket_number": w.winning_ticket_number,
                        "claim_reference": w.claim_reference,
                        "winner_id": w.id,
                    }
                    for w in existing_winners
                ]
                self.db.rollback()  # Release the lock cleanly
                return {
                    "draw_id": draw_record.id,
                    "campaign_id": campaign_id,
                    "status": "COMPLETED",
                    "total_tickets": snapshot.total_active_tickets if snapshot else 0,
                    "total_participants": len(snapshot.snapshot_data) if snapshot else 0,
                    "commit_hash": draw_record.commit_hash,
                    "revealed_secret": draw_record.revealed_secret,
                    "snapshot_hash": snapshot.snapshot_hash if snapshot else None,
                    "algorithm_version": draw_record.algorithm_version,
                    "winners": winners_data,
                }

            if draw_record.status != "DRAWING":
                raise CampaignServiceError(
                    f"CampaignDraw {draw_id} is in status '{draw_record.status}', expected 'DRAWING'."
                )
            if not draw_record.pending_secret:
                raise CampaignServiceError(
                    f"CampaignDraw {draw_id} has no pending_secret. Stage 1 may not have committed."
                )

            # Register the attempt durably before execution begins.
            draw_record.stage2_attempts += 1
            draw_record.stage2_started_at = now
            self.db.commit()
            logger.info(
                "stage2_attempt_registered: draw_id=%d attempt=%d",
                draw_id,
                draw_record.stage2_attempts,
            )

        except CampaignServiceError:
            self.db.rollback()
            raise
        except Exception as exc:
            self.db.rollback()
            logger.exception("Stage 2 attempt registration failed for draw %s.", draw_id)
            raise exc

        # ------------------------------------------------------------------
        # Transaction B: Execution (winner selection and secret reveal)
        # ------------------------------------------------------------------
        try:
            # Re-lock the row after Transaction A committed.
            draw_record = self.db.scalar(
                select(CampaignDraw)
                .where(CampaignDraw.id == draw_id)
                .with_for_update()
            )
            if not draw_record:
                raise CampaignServiceError(f"CampaignDraw {draw_id} not found (Transaction B).")

            # Double-check idempotency: another process may have completed between A and B.
            if draw_record.status == "COMPLETED":
                logger.info(
                    "stage2_race_completed_concurrently: draw_id=%d returning existing results",
                    draw_id,
                )
                campaign_id = draw_record.campaign_id
                snapshot = self.db.get(CampaignDrawSnapshot, draw_record.snapshot_id)
                existing_winners = list(
                    self.db.scalars(
                        select(CampaignWinner)
                        .where(CampaignWinner.draw_id == draw_id)
                        .order_by(CampaignWinner.id.asc())
                    )
                )
                winners_data = [
                    {
                        "user_id": w.user_id,
                        "prize_id": w.prize_id,
                        "winning_ticket_number": w.winning_ticket_number,
                        "claim_reference": w.claim_reference,
                        "winner_id": w.id,
                    }
                    for w in existing_winners
                ]
                self.db.rollback()
                return {
                    "draw_id": draw_record.id,
                    "campaign_id": campaign_id,
                    "status": "COMPLETED",
                    "total_tickets": snapshot.total_active_tickets if snapshot else 0,
                    "total_participants": len(snapshot.snapshot_data) if snapshot else 0,
                    "commit_hash": draw_record.commit_hash,
                    "revealed_secret": draw_record.revealed_secret,
                    "snapshot_hash": snapshot.snapshot_hash if snapshot else None,
                    "algorithm_version": draw_record.algorithm_version,
                    "winners": winners_data,
                }

            campaign = self.db.get(Campaign, draw_record.campaign_id)
            if not campaign:
                raise CampaignServiceError(f"Campaign {draw_record.campaign_id} not found.")

            snapshot = self.db.get(CampaignDrawSnapshot, draw_record.snapshot_id)
            if not snapshot:
                raise CampaignServiceError(f"CampaignDrawSnapshot {draw_record.snapshot_id} not found.")

            # Retrieve the secret from the durable Stage 1 bridge.
            draw_secret = draw_record.pending_secret
            campaign_id = draw_record.campaign_id

            # Integrity verification: re-derive commit_hash and assert it matches.
            expected_commit = hashlib.sha256(
                f"{campaign_id}:{snapshot.snapshot_hash}:{draw_secret}:{draw_record.algorithm_version}".encode()
            ).hexdigest()
            if expected_commit != draw_record.commit_hash:
                raise CampaignServiceError(
                    "Stage 2 commitment verification failed: commit_hash mismatch. "
                    "The pending_secret does not match the committed hash."
                )

            intervals = snapshot.snapshot_data
            total_tickets = snapshot.total_active_tickets

            prizes = list(
                self.db.scalars(
                    select(CampaignPrize)
                    .where(CampaignPrize.campaign_id == campaign_id)
                    .order_by(CampaignPrize.rank.asc())
                )
            )
            if not prizes:
                raise CampaignServiceError("Cannot complete draw: campaign has no configured prizes.")

            # Winner selection — business logic unchanged.
            winners_data = self._select_winners_in_memory(
                intervals=intervals,
                total_tickets=total_tickets,
                prizes=prizes,
                draw_secret=draw_secret,
                snapshot_hash=snapshot.snapshot_hash,
                allow_multiple_wins=campaign.allow_multiple_wins_per_user,
            )

            # Persist winners and queue winner notifications.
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

                # Outbox notification for winner (idempotency_key prevents duplicates)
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

            # Atomic swap: reveal pending_secret → revealed_secret, clear pending_secret.
            # This MUST happen in the same transaction as winner persistence.
            draw_record.revealed_secret = draw_secret
            draw_record.pending_secret = None    # Cleared — secret is now public
            draw_record.status = "COMPLETED"
            draw_record.completed_at = now
            campaign.status = CampaignStatus.DRAWN.value
            campaign.updated_at = now

            self.db.commit()

            # Post-commit: Enqueue global winner broadcast if enabled for this campaign.
            # Independent from the draw commit; a broadcast failure never invalidates the draw.
            if getattr(campaign, "winner_broadcast_enabled", False):
                try:
                    from .campaign_broadcast import enqueue_campaign_winner_broadcast
                    enqueue_campaign_winner_broadcast(
                        db=self.db,
                        campaign_id=campaign_id,
                        draw_id=draw_record.id,
                        winners_data=winners_data,
                    )
                except Exception:
                    logger.exception(
                        "campaign_winner_broadcast_enqueue_failed: campaign_id=%d draw_id=%d",
                        campaign_id,
                        draw_record.id,
                    )

            logger.info(
                "stage2_completed: draw_id=%d campaign_id=%d winners=%d attempt=%d",
                draw_record.id,
                campaign_id,
                len(created_winners),
                draw_record.stage2_attempts,
            )

            return {
                "draw_id": draw_record.id,
                "campaign_id": campaign_id,
                "status": "COMPLETED",
                "total_tickets": total_tickets,
                "total_participants": len(intervals),
                "commit_hash": draw_record.commit_hash,
                "revealed_secret": draw_secret,
                "snapshot_hash": snapshot.snapshot_hash,
                "algorithm_version": draw_record.algorithm_version,
                "winners": winners_data,
            }

        except CampaignServiceError:
            self.db.rollback()
            # pending_secret is retained in DB (rollback preserves it) — Stage 2 can be retried.
            raise
        except Exception as exc:
            self.db.rollback()
            logger.exception("Stage 2 draw (reveal) failed for draw %s.", draw_id)
            # pending_secret is retained in DB (rollback preserves it) so Stage 2 can be retried.
            raise exc

    # ---------------------------------------------------------------------------
    # Phase 2: Watchdog — abandoned DRAWING draw recovery
    # ---------------------------------------------------------------------------

    def recover_abandoned_draws(self, max_draws: int = 5) -> int:
        """Watchdog: recover DRAWING draws whose Stage 2 execution crashed or never started.

        A draw is considered stale (eligible for recovery) if:

            CampaignDraw.status == 'DRAWING'
            AND (
                CampaignDraw.stage2_started_at IS NULL          -- Stage 2 never attempted
                OR CampaignDraw.stage2_started_at <= stale_cutoff  -- Stage 2 attempted but abandoned
            )

        The stale_cutoff is:
            utc_now() - CAMPAIGN_DRAW_STAGE2_STALE_SECONDS  (default 60 s)

        This correctly handles the critical crash scenario where Stage 1 committed
        (CampaignDraw.status = DRAWING, pending_secret intact) but the process crashed
        before Stage 2 Transaction A even started (stage2_started_at IS NULL).

        MAX_ATTEMPTS behaviour:
            If stage2_attempts >= CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS the draw is
            permanently marked FAILED and the parent campaign is transitioned from
            DRAWING → ENDED (the only valid non-DRAWN terminal transition from DRAWING
            according to the existing state machine).

        Concurrency safety:
            - Uses with_for_update(skip_locked=True) so concurrent watchdog ticks
              skip rows that another process is already working on.
            - Each recovery attempt calls execute_draw_stage2() which itself acquires
              row-level locks (Transaction A + Transaction B pattern).

        Returns:
            The number of draws where recovery was attempted (including those that
            reached max attempts and were marked FAILED).
        """
        stale_cutoff = utc_now() - timedelta(seconds=CAMPAIGN_DRAW_STAGE2_STALE_SECONDS)

        stale_draws = list(
            self.db.scalars(
                select(CampaignDraw)
                .where(
                    CampaignDraw.status == "DRAWING",
                    or_(
                        CampaignDraw.stage2_started_at.is_(None),
                        CampaignDraw.stage2_started_at <= stale_cutoff,
                    ),
                )
                .with_for_update(skip_locked=True)
                .limit(max_draws)
            )
        )

        if not stale_draws:
            self.db.rollback()  # Release lock cleanly
            return 0

        # Collect IDs and attempt counts before releasing the selection lock.
        stale_draw_ids = [(d.id, d.stage2_attempts) for d in stale_draws]
        self.db.rollback()  # Release the SELECT … FOR UPDATE selection lock

        processed = 0
        for draw_id, current_attempts in stale_draw_ids:
            # Permanent failure path: max attempts exhausted.
            if current_attempts >= CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS:
                try:
                    self._mark_draw_permanently_failed(draw_id, current_attempts)
                    processed += 1
                    logger.error(
                        "stage2_watchdog_permanent_failure: draw_id=%d attempts=%d "
                        "marking FAILED and campaign ENDED",
                        draw_id,
                        current_attempts,
                    )
                except Exception:
                    logger.exception(
                        "stage2_watchdog_permanent_failure_mark_failed: draw_id=%d", draw_id
                    )
                continue

            # Normal recovery path: attempt Stage 2 execution.
            try:
                logger.warning(
                    "stage2_watchdog_recovery_attempt: draw_id=%d prior_attempts=%d stale_cutoff=%s",
                    draw_id,
                    current_attempts,
                    stale_cutoff.isoformat(),
                )
                self.execute_draw_stage2(draw_id)
                processed += 1
                logger.info("stage2_watchdog_recovered: draw_id=%d", draw_id)
            except CampaignServiceError as exc:
                # CampaignServiceError from idempotent-COMPLETED path is benign.
                logger.info(
                    "stage2_watchdog_skip: draw_id=%d reason=%s",
                    draw_id,
                    str(exc)[:200],
                )
            except Exception:
                logger.exception("stage2_watchdog_recovery_failed: draw_id=%d", draw_id)

        return processed

    def _mark_draw_permanently_failed(self, draw_id: int, attempts: int) -> None:
        """Permanently mark a draw FAILED and return its campaign to ENDED.

        Called by the watchdog when stage2_attempts >= CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS.
        Uses a separate transaction so the failure record is committed atomically.

        Post-conditions:
            CampaignDraw.status       = 'FAILED'
            CampaignDraw.draw_metadata contains failure_reason and failed_at
            Campaign.status           = 'ENDED'   (DRAWING → ENDED is a valid transition)
        """
        now = utc_now()
        try:
            draw_record = self.db.scalar(
                select(CampaignDraw)
                .where(CampaignDraw.id == draw_id)
                .with_for_update()
            )
            if not draw_record:
                logger.error("stage2_permanent_fail_draw_not_found: draw_id=%d", draw_id)
                self.db.rollback()
                return

            # Idempotency: already resolved (e.g. completed by another worker).
            if draw_record.status != "DRAWING":
                logger.info(
                    "stage2_permanent_fail_already_resolved: draw_id=%d status=%s",
                    draw_id,
                    draw_record.status,
                )
                self.db.rollback()
                return

            campaign = self.db.get(Campaign, draw_record.campaign_id)
            if not campaign:
                logger.error(
                    "stage2_permanent_fail_campaign_not_found: draw_id=%d campaign_id=%d",
                    draw_id,
                    draw_record.campaign_id,
                )
                self.db.rollback()
                return

            failure_reason = (
                f"Stage 2 permanently failed after {attempts} attempts "
                f"(max={CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS}). "
                "Manual intervention required."
            )
            # Persist failure metadata using the existing draw_metadata convention.
            existing_meta: dict = dict(draw_record.draw_metadata or {})
            existing_meta["failure_reason"] = failure_reason
            existing_meta["failed_at"] = now.isoformat()
            existing_meta["failed_after_attempts"] = attempts
            draw_record.draw_metadata = existing_meta
            draw_record.status = "FAILED"
            # pending_secret is intentionally cleared to prevent future accidental reveal.
            draw_record.pending_secret = None

            # Transition campaign DRAWING → ENDED (valid per CAMPAIGN_ALLOWED_TRANSITIONS).
            campaign.status = CampaignStatus.ENDED.value
            campaign.updated_at = now

            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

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
            "remaining_seconds": (
                max(0, int((_ensure_utc(campaign.ends_at) - now).total_seconds()))
                if campaign.ends_at
                else 0
            ),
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
                    logger.info("Triggering automatic Stage 1 draw for campaign %s...", c.id)
                    stage1 = self.execute_draw(c.id, triggered_by="AUTO_WORKER")
                    logger.info("Triggering automatic Stage 2 draw for campaign %s (draw %s)...", c.id, stage1["draw_id"])
                    self.execute_draw_stage2(stage1["draw_id"])
            except Exception:
                logger.exception("Failed auto-draw for campaign %s", c.id)

        # 4. Watchdog: recover abandoned DRAWING draws.
        # Recovers draws where stage2_started_at IS NULL (Stage 2 never attempted)
        # OR stage2_started_at <= now - CAMPAIGN_DRAW_STAGE2_STALE_SECONDS (60 s).
        # Draws that have exceeded CAMPAIGN_DRAW_STAGE2_MAX_ATTEMPTS are marked FAILED
        # and their campaigns are returned to ENDED.
        try:
            processed = self.recover_abandoned_draws(max_draws=5)
            if processed:
                logger.info("stage2_watchdog_tick: processed=%d", processed)
        except Exception:
            logger.exception("stage2_watchdog_tick_failed")

        # 5. Watchdog: recover any missing winner broadcasts for DRAWN campaigns
        try:
            from .campaign_broadcast import recover_missing_campaign_broadcasts
            recovered_bcasts = recover_missing_campaign_broadcasts(self.db)
            if recovered_bcasts:
                logger.info("stage2_broadcast_recovery_tick: recovered=%d", recovered_bcasts)
        except Exception:
            logger.exception("stage2_broadcast_recovery_tick_failed")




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
            campaign_title = str(payload.get("campaign_title") or "")
            prize_title = str(payload.get("prize_title") or "")
            prize_image_url = payload.get("prize_image_url")
            winner_id = payload.get("winner_id")
            claim_reference = str(payload.get("claim_reference") or "")

            user_lang_code = db.scalar(
                select(User.language_code).where(User.telegram_user_id == recipient_id)
            )
            lang = resolve_lang(user_lang_code)

            message_text = t_campaign_winner_notification(
                lang=lang,
                campaign_title=campaign_title,
                prize_title=prize_title,
                claim_ref=claim_reference,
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
