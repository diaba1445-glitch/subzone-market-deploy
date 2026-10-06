"""app/services/referral_service.py

Core Referral & Instant Giveaway Chance domain service engine.
Manages:
  - Deep-link referral registration with self-referral and duplicate guards.
  - Tier 1 (Silver) instant chances granted on friend registration (with daily caps).
  - Tier 2 (Gold) chances granted on qualifying first purchase (with anti-fraud guards).
  - Concurrency-safe lucky box claiming and zero-cost grant order creation.
  - Admin singleton configuration, statistics, and audit trail.
"""
from __future__ import annotations

from datetime import UTC, datetime, timezone
from decimal import Decimal
import logging
import secrets
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    AuditLog,
    Order,
    Payment,
    Product,
    Referral,
    ReferralChance,
    ReferralSettings,
    User,
)
from ..state_machine import OrderStatus

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


class ReferralService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings

    def get_settings(self) -> ReferralSettings:
        """Return the singleton ReferralSettings, creating it with defaults if missing."""
        cfg = self.db.get(ReferralSettings, ReferralSettings.SINGLETON_ID)
        if cfg is None:
            try:
                now = utc_now()
                cfg = ReferralSettings(
                    id=ReferralSettings.SINGLETON_ID,
                    is_enabled=True,
                    tier1_enabled=True,
                    tier1_reward_mode="LUCKY_BOX",
                    tier1_giveaway_id=None,
                    tier1_reward_friend=True,
                    tier1_wallet_amount=Decimal("0.00"),
                    tier1_wallet_friend_amount=Decimal("0.00"),
                    tier1_win_rate_percent=Decimal("15.00"),
                    tier1_daily_cap=3,
                    tier1_prize_text="5% Discount Code: WELCOME5",
                    tier2_enabled=True,
                    tier2_min_order_amount=Decimal("50.00"),
                    tier2_win_rate_percent=Decimal("100.00"),
                    tier2_product_id=None,
                    tier2_reward_friend=True,
                    anti_fraud_same_phone=True,
                    updated_at=now,
                    updated_by="system",
                )
                self.db.add(cfg)
                self.db.commit()
                self.db.refresh(cfg)
            except IntegrityError:
                self.db.rollback()
                cfg = self.db.get(ReferralSettings, ReferralSettings.SINGLETON_ID)
        return cfg

    def update_settings(self, **kwargs: Any) -> ReferralSettings:
        """Update referral settings."""
        cfg = self.get_settings()

        target_mode = kwargs.get("tier1_reward_mode", cfg.tier1_reward_mode)
        if target_mode == "WALLET":
            target_wallet_amt = kwargs.get("tier1_wallet_amount", cfg.tier1_wallet_amount)
            if target_wallet_amt is not None and Decimal(str(target_wallet_amt)) <= Decimal("0.00"):
                raise ValueError("In WALLET mode, tier1_wallet_amount must be greater than 0")
            target_reward_friend = kwargs.get("tier1_reward_friend", cfg.tier1_reward_friend)
            if target_reward_friend:
                target_friend_amt = kwargs.get("tier1_wallet_friend_amount", cfg.tier1_wallet_friend_amount)
                if target_friend_amt is not None and Decimal(str(target_friend_amt)) <= Decimal("0.00"):
                    raise ValueError("In WALLET mode with friend reward enabled, tier1_wallet_friend_amount must be greater than 0")

        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        cfg.updated_at = utc_now()
        self.db.commit()
        self.db.refresh(cfg)
        return cfg

    def register_referral(
        self, referrer_telegram_id: int, referee_telegram_id: int
    ) -> tuple[Referral | None, str]:
        """Register a new referral link click.

        Returns (Referral, status_code).
        Status codes:
          - "SUCCESS": Referral recorded and Tier 1 chance granted (if within daily cap).
          - "SUCCESS_CAPPED": Referral recorded, but Tier 1 daily cap reached so no chance granted.
          - "SELF_REFERRAL": Referrer and referee are the same person.
          - "REFERRER_NOT_FOUND": Referrer does not exist in the database.
          - "ALREADY_REFERRED": Referee was already referred by someone.
          - "ALREADY_CUSTOMER": Referee already has completed orders in the system.
          - "DISABLED": Referral system is currently disabled by admin.
        """
        cfg = self.get_settings()
        if not cfg.is_enabled:
            return None, "DISABLED"

        if referrer_telegram_id == referee_telegram_id:
            return None, "SELF_REFERRAL"

        referrer = self.db.scalar(select(User).where(User.telegram_user_id == referrer_telegram_id))
        if referrer is None:
            return None, "REFERRER_NOT_FOUND"

        referee = self.db.scalar(select(User).where(User.telegram_user_id == referee_telegram_id))
        if referee is None:
            # If referee User record doesn't exist yet, create minimal record
            now = utc_now()
            referee = User(
                telegram_user_id=referee_telegram_id,
                registered_at=now,
                last_activity_at=now,
            )
            self.db.add(referee)
            self.db.flush()

        # Acquire row-level locks on both users in deterministic order to prevent race conditions
        u1_id, u2_id = min(referrer.id, referee.id), max(referrer.id, referee.id)
        if self.db.bind and self.db.bind.dialect.name == "postgresql":
            self.db.execute(
                select(User.id)
                .where(User.id.in_([u1_id, u2_id]))
                .order_by(User.id)
                .with_for_update()
            )

        # Check if referee already has an existing referral
        existing_ref = self.db.scalar(select(Referral).where(Referral.referee_id == referee.id))
        if existing_ref is not None:
            return existing_ref, "ALREADY_REFERRED"

        # Check for mutual referral cycle: Has referee already referred referrer?
        reverse_ref = self.db.scalar(
            select(Referral).where(
                Referral.referrer_id == referee.id,
                Referral.referee_id == referrer.id,
            )
        )
        if reverse_ref is not None:
            return None, "MUTUAL_REFERRAL"

        # Check if referee already has existing orders (not a new customer)
        existing_order = self.db.scalar(
            select(Order).where(
                Order.user_id == referee.id,
                Order.status.in_([
                    OrderStatus.PAYMENT_CONFIRMED.value,
                    OrderStatus.FULFILLMENT_PENDING.value,
                    OrderStatus.FULFILLMENT_PROCESSING.value,
                    OrderStatus.FULFILLED.value,
                ]),
            )
        )
        if existing_order is not None:
            return None, "ALREADY_CUSTOMER"

        try:
            # Create referral
            now = utc_now()
            referral = Referral(
                referrer_id=referrer.id,
                referee_id=referee.id,
                status="PENDING",
                created_at=now,
            )
            self.db.add(referral)
            self.db.flush()

            # Check promotional campaigns for referral join rules
            try:
                from .campaign_service import CampaignService
                CampaignService(self.db, self.settings).process_referral_registered(referral)
            except Exception:
                logger.exception("Failed to process campaign entries for referral registration %s", referral.id)

            # Check Tier 1 daily cap for the referrer (using Africa/Cairo calendar day)
            status_code = "SUCCESS"
            if cfg.tier1_enabled:
                cairo_tz = ZoneInfo("Africa/Cairo")
                cairo_now = now.astimezone(cairo_tz)
                cairo_today_start = cairo_now.replace(hour=0, minute=0, second=0, microsecond=0)
                today_start_utc = cairo_today_start.astimezone(timezone.utc)

                today_count = self.db.scalar(
                    select(func.count(ReferralChance.id)).where(
                        ReferralChance.user_id == referrer.id,
                        ReferralChance.created_at >= today_start_utc,
                    )
                ) or 0

                reward_mode = getattr(cfg, "tier1_reward_mode", "GIVEAWAY")
                if today_count < cfg.tier1_daily_cap:
                    if reward_mode == "WALLET":
                        from .wallet_service import WalletService, quantize_money
                        wallet_amt = quantize_money(getattr(cfg, "tier1_wallet_amount", Decimal("0.00")))
                        friend_amt = quantize_money(getattr(cfg, "tier1_wallet_friend_amount", Decimal("0.00")))
                        reward_friend = getattr(cfg, "tier1_reward_friend", True)

                        if wallet_amt <= Decimal("0.00"):
                            logger.warning("Referral %s: WALLET mode active but tier1_wallet_amount is <= 0", referral.id)
                            referral.tier1_reward_status = "SKIPPED"
                        else:
                            wallet_svc = WalletService(self.db)
                            referee_display = referee.username or referee.first_name or f"User #{referee.telegram_user_id or referee.id}"
                            # 1. Credit referrer wallet (Rank 9 row lock inside WalletService.credit)
                            referrer_wallet = wallet_svc.get_or_create_wallet(customer_id=referrer.id, currency="EGP")
                            wallet_svc.credit(
                                wallet_id=referrer_wallet.id,
                                amount=wallet_amt,
                                type="REFERRAL_REWARD",
                                reference_type="REFERRAL",
                                reference_id=f"{referral.id}:referrer",
                                idempotency_key=f"ref_reward:{referral.id}:referrer",
                                description=f"Referral registration reward for inviting @{referee_display}",
                                metadata={"referral_id": referral.id, "referee_id": referee.id, "role": "referrer"},
                            )
                            referrer_chance = ReferralChance(
                                user_id=referrer.id,
                                referral_id=referral.id,
                                tier="WALLET",
                                status="CLAIMED",
                                result="WIN",
                                reward_details=f"{wallet_amt} EGP Wallet Deposit",
                                created_at=now,
                                claimed_at=now,
                            )
                            self.db.add(referrer_chance)

                            # 2. Credit referee wallet if enabled
                            if reward_friend and friend_amt > Decimal("0.00"):
                                referrer_display = referrer.username or referrer.first_name or f"User #{referrer.telegram_user_id or referrer.id}"
                                referee_wallet = wallet_svc.get_or_create_wallet(customer_id=referee.id, currency="EGP")
                                wallet_svc.credit(
                                    wallet_id=referee_wallet.id,
                                    amount=friend_amt,
                                    type="REFERRAL_REWARD",
                                    reference_type="REFERRAL",
                                    reference_id=f"{referral.id}:referee",
                                    idempotency_key=f"ref_reward:{referral.id}:referee",
                                    description=f"Referral welcome bonus for joining via @{referrer_display}",
                                    metadata={"referral_id": referral.id, "referrer_id": referrer.id, "role": "referee"},
                                )
                                referee_chance = ReferralChance(
                                    user_id=referee.id,
                                    referral_id=referral.id,
                                    tier="WALLET",
                                    status="CLAIMED",
                                    result="WIN",
                                    reward_details=f"{friend_amt} EGP Wallet Deposit",
                                    created_at=now,
                                    claimed_at=now,
                                )
                                self.db.add(referee_chance)

                            referral.tier1_reward_status = "ISSUED"
                    elif reward_mode == "GIVEAWAY":
                        tier_label = "GIVEAWAY"
                        gw_id = cfg.tier1_giveaway_id
                        referrer_chance = ReferralChance(
                            user_id=referrer.id,
                            referral_id=referral.id,
                            tier=tier_label,
                            giveaway_id=gw_id,
                            status="AVAILABLE",
                            created_at=now,
                        )
                        self.db.add(referrer_chance)
                        if getattr(cfg, "tier1_reward_friend", True):
                            referee_chance = ReferralChance(
                                user_id=referee.id,
                                referral_id=referral.id,
                                tier=tier_label,
                                giveaway_id=gw_id,
                                status="AVAILABLE",
                                created_at=now,
                            )
                            self.db.add(referee_chance)
                        referral.tier1_reward_status = "ISSUED"
                    else:
                        tier_label = "SILVER"
                        referrer_chance = ReferralChance(
                            user_id=referrer.id,
                            referral_id=referral.id,
                            tier=tier_label,
                            status="AVAILABLE",
                            created_at=now,
                        )
                        self.db.add(referrer_chance)
                        if getattr(cfg, "tier1_reward_friend", True):
                            referee_chance = ReferralChance(
                                user_id=referee.id,
                                referral_id=referral.id,
                                tier=tier_label,
                                status="AVAILABLE",
                                created_at=now,
                            )
                            self.db.add(referee_chance)
                        referral.tier1_reward_status = "ISSUED"
                else:
                    status_code = "SUCCESS_CAPPED"
                    referral.tier1_reward_status = "CAPPED"
            else:
                referral.tier1_reward_status = "DISABLED"

            self.db.commit()

            # Check Referral Sprint Competition progress for inviter
            try:
                from .referral_competition_service import ReferralCompetitionService
                ReferralCompetitionService(self.db, self.settings).on_referral_recorded(referral)
            except Exception:
                logger.exception("Failed to evaluate referral competition for referral %s", referral.id)

            return referral, status_code
        except IntegrityError as exc:
            self.db.rollback()
            # Race condition recovery: concurrent worker already inserted Referral for this referee
            existing_ref = self.db.scalar(
                select(Referral).where(Referral.referee_id == referee.id)
            )
            if existing_ref is not None:
                return existing_ref, "ALREADY_REFERRED"
            err_str = str(exc).lower()
            if "referee_id" in err_str:
                return None, "ALREADY_REFERRED"
            raise
        except Exception:
            self.db.rollback()
            raise

    def handle_order_completed(
        self, order: Order, caller_owns_commit: bool = False
    ) -> list[ReferralChance]:
        """Triggered when an order is completed/paid.

        Checks if the order author is an unconverted referee, evaluates minimum
        order threshold and anti-fraud checks, and unlocks Tier 2 (Gold) chances.

        Supports caller-owned transaction semantics via caller_owns_commit=True.
        """
        cfg = self.get_settings()
        if not cfg.is_enabled or not cfg.tier2_enabled:
            return []

        referral = self.db.scalar(
            select(Referral).where(
                Referral.referee_id == order.user_id,
                Referral.status == "PENDING",
            )
        )
        if referral is None:
            return []

        # Check minimum order amount
        order_total = Decimal(str(order.customer_amount or order.customer_price or 0))
        if order_total < cfg.tier2_min_order_amount:
            logger.info(
                "Order %s total %s is below referral qualification threshold %s",
                order.id,
                order_total,
                cfg.tier2_min_order_amount,
            )
            return []

        # Anti-fraud: same payment wallet/phone number check.
        # Subzone Wallet is an internal platform balance, NOT an external mobile wallet MSISDN.
        # Skip anti-fraud same-phone matching entirely for subzone_wallet, and exclude "WLLT" from sentinel set.
        is_internal_wallet = (order.payment is not None and order.payment.wallet_method == "subzone_wallet")
        if not is_internal_wallet and cfg.anti_fraud_same_phone and order.payment and order.payment.wallet_number_last4:
            ref_last4 = order.payment.wallet_number_last4
            if ref_last4 not in {"", "FREE", "STAR", "WLLT"}:
                # Check if the referrer ever used this exact wallet number
                referrer_matching_order = self.db.scalar(
                    select(Order)
                    .join(Payment)
                    .where(
                        Order.user_id == referral.referrer_id,
                        Payment.wallet_number_last4 == ref_last4,
                    )
                )
                if referrer_matching_order is not None:
                    logger.warning(
                        "ANTI_FRAUD_TRIGGERED: Referee order %s used wallet last4 %s matching referrer %s",
                        order.id,
                        ref_last4,
                        referral.referrer_id,
                    )
                    referral.status = "REJECTED"
                    if not caller_owns_commit:
                        self.db.commit()
                    else:
                        self.db.flush()
                    return []

        now = utc_now()
        referral.status = "CONVERTED"
        referral.qualifying_order_id = order.id
        referral.converted_at = now

        # Check promotional campaigns for referral purchase rules
        try:
            from .campaign_service import CampaignService
            CampaignService(self.db, self.settings).process_referral_purchased(referral, order)
        except Exception:
            logger.exception("Failed to process campaign entries for referral purchase %s", referral.id)

        created_chances: list[ReferralChance] = []

        # Grant Gold Chance to Referrer
        referrer_chance = ReferralChance(
            user_id=referral.referrer_id,
            referral_id=referral.id,
            tier="GOLD",
            status="AVAILABLE",
            created_at=now,
        )
        self.db.add(referrer_chance)
        created_chances.append(referrer_chance)

        # Optionally grant Gold Chance to Friend (Referee)
        if cfg.tier2_reward_friend:
            friend_chance = ReferralChance(
                user_id=referral.referee_id,
                referral_id=referral.id,
                tier="GOLD",
                status="AVAILABLE",
                created_at=now,
            )
            self.db.add(friend_chance)
            created_chances.append(friend_chance)

        if not caller_owns_commit:
            self.db.commit()
        else:
            self.db.flush()
        return created_chances

    def settle_referral_ticket_reward(self, order: Order) -> CustomerTicket | None:
        """Settle fulfillment-time referral loyalty ticket reward (Wallet Economy v2.7 — Phase 6).

        Triggered exclusively when an order reaches terminal OrderStatus.FULFILLED.
        Acquires Rank 6.5 row lock on Referral (with_for_update) to serialize reward grants.
        Awards configured settings.referral_ticket_reward spendable tickets to the referrer.
        """
        if self.settings is None or self.settings.referral_ticket_reward <= 0:
            return None

        # Lock Referral at Rank 6.5
        referral = self.db.scalar(
            select(Referral)
            .where(
                (Referral.qualifying_order_id == order.id)
                | (
                    (Referral.referee_id == order.user_id)
                    & (Referral.qualifying_order_id.is_(None))
                )
            )
            .with_for_update()
        )
        if referral is None:
            return None

        if referral.qualifying_order_id is None:
            referral.qualifying_order_id = order.id
            referral.status = "CONVERTED"
            referral.converted_at = utc_now()
            self.db.flush()

        from .ticket_service import TicketService

        ticket_service = TicketService(self.db)
        return ticket_service.earn_tickets(
            customer_id=referral.referrer_id,
            amount=self.settings.referral_ticket_reward,
            source_type="REFERRAL_FULFILLED",
            source_id=f"ref_order_{order.id}",
            description=f"Referral reward for referee order #{order.internal_order_id}",
        )

    def claim_chance(self, user_id: int, chance_id: int, chosen_box: int = 1) -> dict[str, Any]:
        """Claim a Lucky Box chance atomically.

        Uses FOR UPDATE lock to prevent race conditions or duplicate claims.
        """
        chance = self.db.scalar(
            select(ReferralChance)
            .where(
                ReferralChance.id == chance_id,
                ReferralChance.user_id == user_id,
            )
            .with_for_update()
        )
        if chance is None:
            raise ValueError("Chance not found or unauthorized")

        if chance.status != "AVAILABLE":
            raise ValueError(f"Chance is not available (current status: {chance.status})")

        cfg = self.get_settings()
        now = utc_now()

        # Determine win rate based on tier
        if chance.tier == "SILVER":
            win_rate = float(cfg.tier1_win_rate_percent)
        else:
            win_rate = float(cfg.tier2_win_rate_percent)

        # Cryptographically secure random roll [0.00, 99.99]
        roll = secrets.randbelow(10000) / 100.0
        is_win = roll < win_rate

        chance.claimed_box = chosen_box
        chance.claimed_at = now
        chance.status = "CLAIMED"

        reward_order = None
        if is_win:
            chance.result = "WIN"
            if chance.tier == "GOLD" and cfg.tier2_product_id:
                # Create zero-cost grant order via OrderService
                from .orders import OrderService
                order_svc = OrderService(self.db, self.settings)
                reward_order = order_svc.create_referral_reward_order(
                    chance_id=chance.id,
                    user_id=user_id,
                    product_id=cfg.tier2_product_id,
                )
                chance.reward_order_id = reward_order.id
                product = self.db.get(Product, cfg.tier2_product_id)
                prod_name = product.name if product else "Digital Product"
                chance.reward_details = f"🏆 Product: {prod_name}"
            else:
                chance.reward_details = (
                    cfg.tier1_prize_text if chance.tier == "SILVER" else "🏆 High-Value Prize"
                )
        else:
            chance.result = "LOSS"
            chance.reward_details = "Hard luck! Invite more friends for more chances! 🍀"

        self.db.commit()

        return {
            "chance_id": chance.id,
            "tier": chance.tier,
            "result": chance.result,
            "reward_details": chance.reward_details,
            "reward_order_id": chance.reward_order_id,
            "claimed_box": chosen_box,
        }

    def get_user_dashboard(self, telegram_user_id: int) -> dict[str, Any]:
        """Return customer referral dashboard metrics and available chances."""
        user = self.db.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        if user is None:
            return {
                "friends_joined": 0,
                "friends_purchased": 0,
                "available_silver": 0,
                "available_gold": 0,
                "available_giveaways": [],
                "next_available_chance_id": None,
                "next_available_tier": None,
            }

        joined_count = (
            self.db.scalar(select(func.count(Referral.id)).where(Referral.referrer_id == user.id)) or 0
        )
        purchased_count = (
            self.db.scalar(
                select(func.count(Referral.id)).where(
                    Referral.referrer_id == user.id,
                    Referral.status == "CONVERTED",
                )
            )
            or 0
        )

        silver_count = (
            self.db.scalar(
                select(func.count(ReferralChance.id)).where(
                    ReferralChance.user_id == user.id,
                    ReferralChance.tier == "SILVER",
                    ReferralChance.status == "AVAILABLE",
                )
            )
            or 0
        )
        gold_count = (
            self.db.scalar(
                select(func.count(ReferralChance.id)).where(
                    ReferralChance.user_id == user.id,
                    ReferralChance.tier == "GOLD",
                    ReferralChance.status == "AVAILABLE",
                )
            )
            or 0
        )

        # Next available chance to pick
        next_chance = self.db.scalar(
            select(ReferralChance)
            .where(
                ReferralChance.user_id == user.id,
                ReferralChance.status == "AVAILABLE",
            )
            .order_by(
                # Prioritize Gold first, then Silver
                ReferralChance.tier.desc(),
                ReferralChance.id.asc(),
            )
        )

        # Available giveaway chances grouped by giveaway
        gw_rows = self.db.execute(
            select(
                ReferralChance.giveaway_id,
                func.count(ReferralChance.id).label("count"),
            )
            .where(
                ReferralChance.user_id == user.id,
                ReferralChance.status == "AVAILABLE",
                ReferralChance.giveaway_id.isnot(None),
            )
            .group_by(ReferralChance.giveaway_id)
        ).all()

        global_gw_count = (
            self.db.scalar(
                select(func.count(ReferralChance.id)).where(
                    ReferralChance.user_id == user.id,
                    ReferralChance.status == "AVAILABLE",
                    ReferralChance.giveaway_id.is_(None),
                    ReferralChance.tier == "GIVEAWAY",
                )
            )
            or 0
        )

        from ..models import Giveaway
        giveaways_summary = []
        for gw_id, count in gw_rows:
            gw = self.db.get(Giveaway, gw_id)
            if gw and gw.status == "ACTIVE":
                giveaways_summary.append({
                    "giveaway_id": gw.id,
                    "giveaway_name": gw.name,
                    "available_chances": count,
                })

        if global_gw_count > 0:
            giveaways_summary.insert(0, {
                "giveaway_id": None,
                "giveaway_name": "🌐 Global (Any Active Giveaway)",
                "available_chances": global_gw_count,
            })

        return {
            "friends_joined": joined_count,
            "friends_purchased": purchased_count,
            "available_silver": silver_count,
            "available_gold": gold_count,
            "available_giveaways": giveaways_summary,
            "next_available_chance_id": next_chance.id if next_chance else None,
            "next_available_tier": next_chance.tier if next_chance else None,
        }

    def get_available_giveaway_chances_count(self, user_id: int, giveaway_id: int | None = None) -> int:
        """Count how many unused chances a user has earned.
        If giveaway_id is given, includes chances specific to that giveaway PLUS global chances.
        """
        if giveaway_id is not None:
            return (
                self.db.scalar(
                    select(func.count(ReferralChance.id)).where(
                        ReferralChance.user_id == user_id,
                        ReferralChance.status == "AVAILABLE",
                        or_(
                            ReferralChance.giveaway_id == giveaway_id,
                            and_(
                                ReferralChance.giveaway_id.is_(None),
                                ReferralChance.tier == "GIVEAWAY",
                            ),
                        ),
                    )
                )
                or 0
            )
        return (
            self.db.scalar(
                select(func.count(ReferralChance.id)).where(
                    ReferralChance.user_id == user_id,
                    ReferralChance.status == "AVAILABLE",
                    ReferralChance.tier == "GIVEAWAY",
                )
            )
            or 0
        )

    def consume_giveaway_chance(self, user_id: int, giveaway_id: int) -> ReferralChance | None:
        """Atomically consume 1 referral giveaway chance for a ticket attempt.
        Prefers specific giveaway chance first; falls back to global giveaway chance.
        """
        # 1. Try to find a specific chance for this giveaway
        chance = self.db.scalar(
            select(ReferralChance)
            .where(
                ReferralChance.user_id == user_id,
                ReferralChance.giveaway_id == giveaway_id,
                ReferralChance.status == "AVAILABLE",
            )
            .order_by(ReferralChance.id.asc())
            .with_for_update()
        )
        # 2. If no specific chance, try to find a global chance (giveaway_id is None, tier == "GIVEAWAY")
        if chance is None:
            chance = self.db.scalar(
                select(ReferralChance)
                .where(
                    ReferralChance.user_id == user_id,
                    ReferralChance.giveaway_id.is_(None),
                    ReferralChance.tier == "GIVEAWAY",
                    ReferralChance.status == "AVAILABLE",
                )
                .order_by(ReferralChance.id.asc())
                .with_for_update()
            )

        if chance is not None:
            chance.status = "CLAIMED"
            chance.claimed_at = utc_now()
            self.db.flush()
        return chance

    def get_admin_stats(self) -> dict[str, Any]:
        """Aggregate referral program statistics for the admin dashboard."""
        total_referrals = self.db.scalar(select(func.count(Referral.id))) or 0
        converted_referrals = (
            self.db.scalar(select(func.count(Referral.id)).where(Referral.status == "CONVERTED")) or 0
        )
        rejected_referrals = (
            self.db.scalar(select(func.count(Referral.id)).where(Referral.status == "REJECTED")) or 0
        )

        total_chances = self.db.scalar(select(func.count(ReferralChance.id))) or 0
        claimed_chances = (
            self.db.scalar(select(func.count(ReferralChance.id)).where(ReferralChance.status == "CLAIMED"))
            or 0
        )
        total_wins = (
            self.db.scalar(select(func.count(ReferralChance.id)).where(ReferralChance.result == "WIN"))
            or 0
        )

        conversion_rate = (
            (converted_referrals / total_referrals * 100) if total_referrals > 0 else 0.0
        )

        return {
            "total_referrals": total_referrals,
            "converted_referrals": converted_referrals,
            "rejected_referrals": rejected_referrals,
            "conversion_rate_percent": round(conversion_rate, 2),
            "total_chances_issued": total_chances,
            "total_chances_claimed": claimed_chances,
            "total_wins": total_wins,
        }
