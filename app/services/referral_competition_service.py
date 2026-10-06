"""app/services/referral_competition_service.py

Referral Sprint Competition domain service engine.
Manages:
  - Time-bounded "First to X referrals" competitions.
  - Concurrency-safe atomic winner crowning (first-past-the-post).
  - Multi-tier reward fulfillment (Wallet Credit, Giveaway Tickets, Promo Code).
  - Direct Winner Telegram DM and Public Broadcast Announcements (Manual Draft or Auto-Broadcast).
  - Authoritative live operations dashboard and leaderboard derivation.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import html
import logging
from typing import Any

from sqlalchemy import and_, asc, desc, func, or_, select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    AdminUser,
    BroadcastDraft,
    Giveaway,
    Referral,
    ReferralChance,
    ReferralCompetition,
    User,
    utc_now,
)
from .admin_audit import log_admin_audit

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class ReferralCompetitionService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        if settings is not None:
            self.settings = settings
        else:
            try:
                from ..config import get_settings
                self.settings = get_settings()
            except Exception:
                self.settings = None

    # -----------------------------------------------------------------------
    # Lifecycle & Query Operations
    # -----------------------------------------------------------------------

    def sync_competition_status(self, comp: ReferralCompetition, now: datetime | None = None) -> ReferralCompetition:
        """Evaluate date boundaries and transition SCHEDULED/ACTIVE/EXPIRED."""
        _now = _ensure_utc(now) or utc_now()
        starts_at = _ensure_utc(comp.starts_at)
        ends_at = _ensure_utc(comp.ends_at)

        changed = False
        if comp.status == "SCHEDULED" and starts_at and _now >= starts_at:
            if ends_at and _now >= ends_at:
                comp.status = "EXPIRED"
                changed = True
            else:
                comp.status = "ACTIVE"
                changed = True
        elif comp.status == "ACTIVE" and ends_at and _now >= ends_at:
            # Time interval expired without a winner reaching target
            comp.status = "EXPIRED"
            changed = True

        if changed:
            comp.updated_at = _now
            self.db.commit()
            self.db.refresh(comp)

        return comp

    def get_active_or_current_competition(self, now: datetime | None = None) -> ReferralCompetition | None:
        """Find the currently active or most recently running competition."""
        _now = _ensure_utc(now) or utc_now()
        comps = list(
            self.db.scalars(
                select(ReferralCompetition)
                .where(ReferralCompetition.status.in_(["ACTIVE", "SCHEDULED"]))
                .order_by(ReferralCompetition.starts_at.asc())
            )
        )
        for c in comps:
            self.sync_competition_status(c, _now)
            if c.status == "ACTIVE":
                return c

        # If none active right now, return next scheduled if any
        for c in comps:
            if c.status == "SCHEDULED":
                return c

        return None

    def list_competitions(self, limit: int = 50) -> list[ReferralCompetition]:
        """List competitions with auto status sync."""
        comps = list(
            self.db.scalars(
                select(ReferralCompetition)
                .order_by(ReferralCompetition.created_at.desc())
                .limit(limit)
            )
        )
        now = utc_now()
        for c in comps:
            if c.status in ("SCHEDULED", "ACTIVE"):
                self.sync_competition_status(c, now)
        return comps

    def create_competition(
        self,
        name: str,
        target_referrals: int,
        starts_at: datetime,
        ends_at: datetime,
        description: str | None = None,
        reward_type: str = "WALLET",
        reward_config: dict[str, Any] | None = None,
        announcement_mode: str = "MANUAL_DRAFT",
        created_by: int | None = None,
    ) -> ReferralCompetition:
        """Create and validate a new Referral Sprint Competition."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Competition name cannot be empty.")

        if target_referrals <= 0:
            raise ValueError("Target referrals must be strictly greater than 0.")

        start_utc = _ensure_utc(starts_at)
        end_utc = _ensure_utc(ends_at)
        if not start_utc or not end_utc or end_utc <= start_utc:
            raise ValueError("Competition end time must be strictly after start time.")

        reward_type_clean = (reward_type or "WALLET").upper()
        if reward_type_clean not in ("WALLET", "GIVEAWAY", "LUCKY_BOX", "PROMO_CODE"):
            raise ValueError(f"Invalid reward type: {reward_type}. Must be WALLET, GIVEAWAY, LUCKY_BOX, or PROMO_CODE.")

        config = dict(reward_config or {})
        if reward_type_clean == "WALLET":
            amt = Decimal(str(config.get("amount", 0)))
            if amt <= Decimal("0.00"):
                raise ValueError("Wallet reward amount must be greater than 0.")
            config["amount"] = float(amt)
            config["currency"] = config.get("currency") or "EGP"
        elif reward_type_clean == "GIVEAWAY":
            gw_id = config.get("giveaway_id")
            if not gw_id:
                raise ValueError("Giveaway campaign ID is required for GIVEAWAY reward.")
            gw = self.db.get(Giveaway, gw_id)
            if not gw:
                raise ValueError(f"Giveaway campaign #{gw_id} does not exist.")
            config["tickets"] = int(config.get("tickets") or 1)

        ann_mode = (announcement_mode or "MANUAL_DRAFT").upper()
        if ann_mode not in ("OFF", "MANUAL_DRAFT", "AUTO_BROADCAST"):
            raise ValueError("Announcement mode must be OFF, MANUAL_DRAFT, or AUTO_BROADCAST.")

        # Check for overlapping active or scheduled competition
        overlapping = self.db.scalar(
            select(ReferralCompetition).where(
                ReferralCompetition.status.in_(["ACTIVE", "SCHEDULED"]),
                ReferralCompetition.starts_at < end_utc,
                ReferralCompetition.ends_at > start_utc,
            )
        )
        if overlapping:
            raise ValueError(
                f"An overlapping competition already exists: '{overlapping.name}' (#{overlapping.id}). "
                "Only one active/scheduled competition is allowed at a time."
            )

        now = utc_now()
        initial_status = "ACTIVE" if start_utc <= now < end_utc else ("EXPIRED" if now >= end_utc else "SCHEDULED")

        comp = ReferralCompetition(
            name=clean_name,
            description=description.strip() if description else None,
            status=initial_status,
            starts_at=start_utc,
            ends_at=end_utc,
            target_referrals=target_referrals,
            reward_type=reward_type_clean,
            reward_config=config,
            announcement_mode=ann_mode,
            reward_status="NONE",
            announcement_status="NONE",
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.db.add(comp)
        self.db.commit()
        self.db.refresh(comp)

        logger.info("Created Referral Competition #%s ('%s', status=%s)", comp.id, comp.name, comp.status)
        return comp

    def cancel_competition(self, competition_id: int, admin_user_id: int | None = None) -> ReferralCompetition:
        """Cancel a running or scheduled competition."""
        comp = self.db.get(ReferralCompetition, competition_id)
        if not comp:
            raise ValueError(f"Competition #{competition_id} not found.")

        if comp.status in ("COMPLETED", "CANCELLED"):
            raise ValueError(f"Cannot cancel competition with status {comp.status}.")

        now = utc_now()
        comp.status = "CANCELLED"
        comp.updated_at = now
        self.db.commit()
        self.db.refresh(comp)

        log_admin_audit(
            db=self.db,
            action="REFERRAL_COMPETITION_CANCELLED",
            admin_user_id=admin_user_id,
            resource_type="referral_competition",
            resource_id=str(comp.id),
            details={"name": comp.name},
        )
        return comp

    def sync_all_active_competitions(self, now: datetime | None = None) -> int:
        """Periodic background evaluation to transition SCHEDULED -> ACTIVE or ACTIVE -> EXPIRED."""
        _now = _ensure_utc(now) or utc_now()
        comps = list(
            self.db.scalars(
                select(ReferralCompetition).where(
                    ReferralCompetition.status.in_(["ACTIVE", "SCHEDULED"])
                )
            )
        )
        expired_or_activated = 0
        for c in comps:
            old_status = c.status
            self.sync_competition_status(c, _now)
            if c.status != old_status:
                expired_or_activated += 1
        return expired_or_activated

    # -----------------------------------------------------------------------
    # Participation & Live Leaderboard Derivation
    # -----------------------------------------------------------------------

    def get_leaderboard(
        self, comp: ReferralCompetition, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Compute live leaderboard strictly from valid referrals created inside competition dates.

        Deterministic ranking criteria:
          1. Higher valid referral count (count DESC)
          2. Reached the count earlier in time (last_at ASC)
          3. Deterministic inviter tie-breaker (referrer_id ASC)
        Optimized with User join to eliminate N+1 query patterns.
        """
        start_utc = _ensure_utc(comp.starts_at)
        end_utc = _ensure_utc(comp.ends_at)

        # Single aggregate query with User join
        q = (
            select(
                Referral.referrer_id,
                func.count(Referral.id).label("count"),
                func.max(Referral.created_at).label("last_at"),
                User.username,
                User.first_name,
                User.telegram_user_id,
            )
            .outerjoin(User, Referral.referrer_id == User.id)
            .where(
                Referral.status != "REJECTED",
                Referral.created_at >= start_utc,
                Referral.created_at <= end_utc,
            )
            .group_by(
                Referral.referrer_id,
                User.username,
                User.first_name,
                User.telegram_user_id,
            )
            .order_by(desc("count"), asc("last_at"), asc(Referral.referrer_id))
            .limit(limit)
        )
        rows = self.db.execute(q).all()

        results: list[dict[str, Any]] = []
        for idx, (ref_id, count, last_at, username, first_name, tg_id) in enumerate(rows, start=1):
            display = f"@{username}" if username else (first_name or f"User #{tg_id or ref_id}")

            pct = min(100.0, round((count / comp.target_referrals) * 100, 1))
            distance = max(0, comp.target_referrals - count)

            results.append({
                "rank": idx,
                "user_id": ref_id,
                "telegram_user_id": tg_id,
                "username": username,
                "display_name": display,
                "referral_count": int(count),
                "progress_percent": pct,
                "distance_to_target": distance,
                "last_referral_at": last_at.isoformat() if last_at else None,
            })

        return results

    def get_live_dashboard(self, competition_id: int) -> dict[str, Any]:
        """Compile complete live status, KPIs, and leaderboard for admin operations."""
        comp = self.db.get(ReferralCompetition, competition_id)
        if not comp:
            raise ValueError(f"Competition #{competition_id} not found.")

        now = utc_now()
        self.sync_competition_status(comp, now)

        start_utc = _ensure_utc(comp.starts_at)
        end_utc = _ensure_utc(comp.ends_at)

        # Total valid referrals across all participants
        total_valid = self.db.scalar(
            select(func.count(Referral.id)).where(
                Referral.status != "REJECTED",
                Referral.created_at >= start_utc,
                Referral.created_at <= end_utc,
            )
        ) or 0

        leaderboard = self.get_leaderboard(comp, limit=10)
        leader = leaderboard[0] if leaderboard else None

        winner_info = None
        if comp.winner_user_id:
            w = self.db.get(User, comp.winner_user_id)
            if w:
                w_name = f"@{w.username}" if w.username else (w.first_name or f"User #{w.telegram_user_id or w.id}")
                winner_info = {
                    "user_id": w.id,
                    "telegram_user_id": w.telegram_user_id,
                    "username": w.username,
                    "display_name": w_name,
                    "won_at": comp.winner_reached_at.isoformat() if comp.winner_reached_at else None,
                    "final_score": comp.winner_referral_count or comp.target_referrals,
                }

        return {
            "id": comp.id,
            "name": comp.name,
            "description": comp.description,
            "status": comp.status,
            "starts_at": comp.starts_at.isoformat() if comp.starts_at else None,
            "ends_at": comp.ends_at.isoformat() if comp.ends_at else None,
            "target_referrals": comp.target_referrals,
            "total_valid_referrals": total_valid,
            "leader": leader,
            "leaderboard": leaderboard,
            "winner": winner_info,
            "reward_type": comp.reward_type,
            "reward_config": comp.reward_config,
            "reward_status": comp.reward_status,
            "reward_reference": comp.reward_reference,
            "announcement_mode": comp.announcement_mode,
            "announcement_status": comp.announcement_status,
            "last_updated": now.isoformat(),
        }

    # -----------------------------------------------------------------------
    # Referral Event Hook & Atomic Winner Crowning
    # -----------------------------------------------------------------------

    def on_referral_recorded(self, referral: Referral) -> ReferralCompetition | None:
        """Triggered immediately when a valid referral is saved.

        Evaluates active competition progress for the inviter. If the inviter
        reaches the target count, atomically crowns the winner and distributes
        rewards.
        """
        ref_created = _ensure_utc(referral.created_at) or utc_now()

        # Find active competition containing this referral timestamp
        comp = self.db.scalar(
            select(ReferralCompetition).where(
                ReferralCompetition.status == "ACTIVE",
                ReferralCompetition.starts_at <= ref_created,
                ReferralCompetition.ends_at >= ref_created,
            )
        )
        if not comp:
            return None

        inviter_id = referral.referrer_id
        start_utc = _ensure_utc(comp.starts_at)
        end_utc = _ensure_utc(comp.ends_at)

        # Count inviter's non-rejected referrals within competition window
        count = self.db.scalar(
            select(func.count(Referral.id)).where(
                Referral.referrer_id == inviter_id,
                Referral.status != "REJECTED",
                Referral.created_at >= start_utc,
                Referral.created_at <= end_utc,
            )
        ) or 0

        if count < comp.target_referrals:
            logger.debug(
                "Inviter %s reached %s/%s referrals in competition #%s",
                inviter_id, count, comp.target_referrals, comp.id,
            )
            return comp

        # -------------------------------------------------------------------
        # CRITICAL ATOMIC WINNER SELECTION
        # Database-level atomic UPDATE ensures exactly ONE concurrent worker
        # can transition status from 'ACTIVE' to 'COMPLETED' with a winner.
        # -------------------------------------------------------------------
        now = utc_now()
        stmt = (
            update(ReferralCompetition)
            .where(
                ReferralCompetition.id == comp.id,
                ReferralCompetition.status == "ACTIVE",
                ReferralCompetition.winner_user_id.is_(None),
            )
            .values(
                status="COMPLETED",
                winner_user_id=inviter_id,
                winner_reached_at=now,
                winner_referral_count=count,
                completed_at=now,
                updated_at=now,
            )
        )
        result = self.db.execute(stmt)
        if result.rowcount == 1:
            # THIS WORKER WON THE ATOMIC RACE!
            self.db.commit()
            self.db.refresh(comp)
            logger.info(
                "CROWNED WINNER: User #%s won Referral Competition #%s ('%s') with %s referrals!",
                inviter_id, comp.id, comp.name, count,
            )

            # Grant reward, send winner DM, and process broadcast
            try:
                self._execute_winner_reward(comp)
            except Exception as exc:
                logger.error("Failed granting reward for competition #%s: %s", comp.id, exc, exc_info=True)

            try:
                self._send_winner_dm(comp)
            except Exception as exc:
                logger.error("Failed sending winner DM for competition #%s: %s", comp.id, exc, exc_info=True)

            try:
                self._process_announcement(comp)
            except Exception as exc:
                logger.error("Failed processing public announcement for competition #%s: %s", comp.id, exc, exc_info=True)

            return comp
        else:
            # Another concurrent request claimed victory milliseconds earlier!
            logger.info(
                "Concurrent race resolution: User #%s hit target but competition #%s was already won.",
                inviter_id, comp.id,
            )
            return comp

    # -----------------------------------------------------------------------
    # Reward Fulfillment (Idempotent)
    # -----------------------------------------------------------------------

    def _execute_winner_reward(self, comp: ReferralCompetition) -> None:
        """Grant configured reward to the competition winner idempotently."""
        if comp.reward_status == "GRANTED":
            logger.info("Competition #%s reward already granted.", comp.id)
            return

        winner = self.db.get(User, comp.winner_user_id) if comp.winner_user_id else None
        if not winner:
            comp.reward_status = "FAILED"
            comp.reward_reference = {"error": "Winner user record not found"}
            self.db.commit()
            return

        cfg = comp.reward_config or {}
        reward_type = comp.reward_type

        try:
            if reward_type == "WALLET":
                from .wallet_service import WalletService, quantize_money

                amt = quantize_money(cfg.get("amount", Decimal("0.00")))
                currency = cfg.get("currency") or "EGP"
                if amt <= Decimal("0.00"):
                    raise ValueError(f"Invalid reward wallet amount: {amt}")

                wallet_svc = WalletService(self.db)
                w = wallet_svc.get_or_create_wallet(customer_id=winner.id, currency=currency)
                tx = wallet_svc.credit(
                    wallet_id=w.id,
                    amount=amt,
                    type="REFERRAL_REWARD",
                    reference_type="REFERRAL_COMPETITION",
                    reference_id=str(comp.id),
                    idempotency_key=f"ref_comp:{comp.id}:{winner.id}",
                    description=f"1st Place Reward — {comp.name}",
                    metadata={"competition_id": comp.id, "target": comp.target_referrals},
                )
                comp.reward_status = "GRANTED"
                comp.reward_reference = {
                    "transaction_id": tx.id,
                    "amount": str(amt),
                    "currency": currency,
                    "granted_at": utc_now().isoformat(),
                }

            elif reward_type == "GIVEAWAY":
                gw_id = cfg.get("giveaway_id")
                tickets = int(cfg.get("tickets") or 1)
                now = utc_now()
                chances = []
                for _ in range(tickets):
                    c = ReferralChance(
                        user_id=winner.id,
                        tier="GIVEAWAY",
                        giveaway_id=gw_id,
                        status="AVAILABLE",
                        reward_details=f"Prize: {tickets} Tickets from {comp.name}",
                        created_at=now,
                    )
                    self.db.add(c)
                    chances.append(c)

                comp.reward_status = "GRANTED"
                comp.reward_reference = {
                    "giveaway_id": gw_id,
                    "tickets": tickets,
                    "granted_at": now.isoformat(),
                }

            elif reward_type in ("LUCKY_BOX", "PROMO_CODE"):
                code = cfg.get("promo_code") or f"RACE-{comp.id}"
                now = utc_now()
                c = ReferralChance(
                    user_id=winner.id,
                    tier="SILVER",
                    status="AVAILABLE",
                    reward_details=f"Promo Prize: {code}",
                    created_at=now,
                )
                self.db.add(c)
                comp.reward_status = "GRANTED"
                comp.reward_reference = {
                    "promo_code": code,
                    "granted_at": now.isoformat(),
                }
            else:
                comp.reward_status = "FAILED"
                comp.reward_reference = {"error": f"Unsupported reward type: {reward_type}"}

            comp.updated_at = utc_now()
            self.db.commit()
            self.db.refresh(comp)
            logger.info("Granted %s reward to winner #%s for competition #%s", reward_type, winner.id, comp.id)
        except Exception as exc:
            self.db.rollback()
            comp.reward_status = "FAILED"
            comp.reward_reference = {"error": str(exc), "failed_at": utc_now().isoformat()}
            comp.updated_at = utc_now()
            self.db.commit()
            raise

    def retry_winner_reward(self, competition_id: int) -> ReferralCompetition:
        """Explicit admin/worker retry for reward distribution on a completed competition.

        Idempotent: if reward was already granted, it safely no-ops without double credit.
        """
        comp = self.db.get(ReferralCompetition, competition_id)
        if not comp:
            raise ValueError(f"Competition #{competition_id} not found.")
        if comp.status != "COMPLETED":
            raise ValueError(f"Cannot grant reward for competition with status {comp.status}.")
        if comp.reward_status == "GRANTED":
            logger.info("Reward already granted for competition #%s", comp.id)
            return comp
        self._execute_winner_reward(comp)
        return comp

    # -----------------------------------------------------------------------
    # Winner Telegram Notification
    # -----------------------------------------------------------------------

    def _send_winner_dm(self, comp: ReferralCompetition) -> None:
        """Send direct congratulations message to the winner via Telegram."""
        if not comp.winner_user_id:
            return

        winner = self.db.get(User, comp.winner_user_id)
        if not winner or not winner.telegram_user_id:
            return

        reward_desc = "Your configured reward"
        cfg = comp.reward_config or {}
        if comp.reward_type == "WALLET":
            reward_desc = f"<b>{cfg.get('amount', 0)} {cfg.get('currency', 'EGP')}</b> credited directly to your SubZone Wallet"
        elif comp.reward_type == "GIVEAWAY":
            reward_desc = f"<b>{cfg.get('tickets', 1)} Giveaway Tickets</b>"
        elif comp.reward_type in ("LUCKY_BOX", "PROMO_CODE"):
            reward_desc = f"Promo Code: <code>{html.escape(str(cfg.get('promo_code', '')))}</code>"

        comp_name_safe = html.escape(comp.name)
        msg = (
            f"🏆 <b>Congratulations! You Won the Referral Sprint!</b>\n\n"
            f"You were the <b>first participant</b> to invite {comp.target_referrals} valid friends in <b>{comp_name_safe}</b>!\n\n"
            f"🎁 <b>Your Reward:</b>\n{reward_desc}\n\n"
            f"<i>Thank you for helping grow the SubZone community! Check your account balance or active tickets in the main menu.</i>"
        )

        try:
            from ..telegram import TelegramClient
            effective_settings = self.settings
            if not effective_settings or not getattr(effective_settings, "telegram_bot_token", None):
                from ..config import Settings as _Settings
                effective_settings = _Settings(telegram_bot_token="bot_token")
            tg = TelegramClient(effective_settings)
            tg.send_message(winner.telegram_user_id, msg)
            logger.info("Sent winner DM to telegram user %s for competition #%s", winner.telegram_user_id, comp.id)
        except Exception as exc:
            logger.warning("Failed sending winner DM for competition #%s: %s", comp.id, exc)

    # -----------------------------------------------------------------------
    # Public Broadcast Announcement
    # -----------------------------------------------------------------------

    def _process_announcement(self, comp: ReferralCompetition) -> None:
        """Dispatch or draft public broadcast announcement according to configured mode."""
        mode = comp.announcement_mode
        if mode == "OFF":
            comp.announcement_status = "NONE"
            self.db.commit()
            return

        # Hardened Idempotency Guard: never create duplicate drafts or re-dispatch
        if comp.announcement_status in ("DRAFT_CREATED", "BROADCAST_SENT"):
            logger.info("Announcement already processed for competition #%s (%s)", comp.id, comp.announcement_status)
            return

        winner = self.db.get(User, comp.winner_user_id) if comp.winner_user_id else None
        winner_display = "Anonymous"
        if winner:
            winner_display = f"@{winner.username}" if winner.username else (winner.first_name or f"User #{winner.telegram_user_id or winner.id}")

        winner_display_safe = html.escape(winner_display)
        comp_name_safe = html.escape(comp.name)

        reward_desc = "a special prize"
        cfg = comp.reward_config or {}
        if comp.reward_type == "WALLET":
            reward_desc = f"<b>{cfg.get('amount', 0)} {cfg.get('currency', 'EGP')}</b>"
        elif comp.reward_type == "GIVEAWAY":
            reward_desc = f"<b>{cfg.get('tickets', 1)} Giveaway Tickets</b>"
        elif comp.reward_type in ("LUCKY_BOX", "PROMO_CODE"):
            reward_desc = f"an exclusive discount code"

        broadcast_msg = (
            f"🏆 <b>Referral Sprint Concluded!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Congratulations to <b>{winner_display_safe}</b>!\n\n"
            f"They were the <b>first</b> to reach {comp.target_referrals} valid invites in the <b>{comp_name_safe}</b> and won {reward_desc}!\n\n"
            f"<i>Stay tuned for future sprints and giveaway opportunities in SubZone Store!</i>"
        )

        miniapp_url = self.settings.get_effective_miniapp_url() if self.settings else None
        button_text = "⚡ Open SubZone Store"
        button_url = miniapp_url or "https://t.me/"

        try:
            from .broadcast_draft_service import BroadcastDraftService

            bds = BroadcastDraftService(self.db, self.settings)

            if mode == "MANUAL_DRAFT":
                # Create draft in Customer Broadcast Center pending approval queue
                draft = BroadcastDraft(
                    event_type="PROMOTION",
                    status="PENDING_APPROVAL",
                    message_text=broadcast_msg,
                    button_text=button_text,
                    button_url=button_url,
                    snapshot_data={
                        "competition_id": comp.id,
                        "competition_name": comp.name,
                        "winner_user_id": comp.winner_user_id,
                        "type": "REFERRAL_SPRINT_WINNER",
                    },
                )
                self.db.add(draft)
                self.db.commit()
                self.db.refresh(draft)
                comp.announcement_status = "DRAFT_CREATED"
                self.db.commit()
                logger.info("Created pending broadcast draft #%s for competition #%s", draft.id, comp.id)

            elif mode == "AUTO_BROADCAST":
                # Immediately dispatch mass broadcast via existing infrastructure
                draft = BroadcastDraft(
                    event_type="PROMOTION",
                    status="PENDING_APPROVAL",
                    message_text=broadcast_msg,
                    button_text=button_text,
                    button_url=button_url,
                    snapshot_data={
                        "competition_id": comp.id,
                        "competition_name": comp.name,
                        "winner_user_id": comp.winner_user_id,
                        "type": "REFERRAL_SPRINT_WINNER",
                    },
                )
                self.db.add(draft)
                self.db.commit()
                self.db.refresh(draft)

                bds._execute_draft_delivery(draft, admin_user_id=comp.created_by, is_auto=True)
                comp.announcement_status = "BROADCAST_SENT"
                self.db.commit()
                logger.info("Dispatched auto-broadcast for competition #%s (draft #%s)", comp.id, draft.id)

        except Exception as exc:
            logger.error("Announcement failed for competition #%s: %s", comp.id, exc, exc_info=True)
            comp.announcement_status = "FAILED"
            self.db.commit()
