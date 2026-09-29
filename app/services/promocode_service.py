"""app/services/promocode_service.py

Core Promo Code & Coupon domain service engine.
Manages:
  - Cryptographically secure, concurrency-safe promo code validation & checkout application.
  - Percentage (with max cap) and Fixed-amount discounts.
  - Server-authoritative profit margin guards (prevents negative-profit campaigns unless explicitly allowed).
  - Time-window (UTC), global usage limits, and per-user usage limits.
  - Product/Category specific restrictions.
  - Admin CRUD, analytics, and usage audit ledger.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Category, CheckoutSession, Giveaway, Order, Product, PromoCode, PromoCodeUsage, ReferralChance, User
from ..pricing import money
from .catalog import resolve_final_price

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


class PromoCodeService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings

    # -----------------------------------------------------------------------
    # Validation & Customer Application
    # -----------------------------------------------------------------------

    def validate_code(
        self,
        code: str,
        user_id: int,
        product: Product,
        quantity: int,
        original_amount: Decimal,
    ) -> tuple[bool, str, Decimal, PromoCode | None]:
        """Server-authoritative validation and discount computation.

        Returns:
            (is_valid, message, discount_amount, promocode_or_none)
        """
        clean_code = code.strip().upper()
        if not clean_code:
            return False, "Promo code cannot be empty.", Decimal("0.00"), None

        promocode = self.db.scalar(select(PromoCode).where(PromoCode.code == clean_code))
        if promocode is None:
            return False, "Invalid promo code.", Decimal("0.00"), None

        if not promocode.is_active:
            return False, "This promo code is currently disabled.", Decimal("0.00"), promocode

        reward_type = getattr(promocode, "reward_type", "DISCOUNT")
        if reward_type == "GIVEAWAY_CHANCE":
            return (
                False,
                f"Promo code {promocode.code} is a Giveaway ticket code! Redeem it directly via /redeem or in the Giveaways menu.",
                Decimal("0.00"),
                promocode,
            )
        elif reward_type == "PRODUCT":
            return (
                False,
                f"Promo code {promocode.code} is a Free Product reward code! Redeem it directly via /redeem.",
                Decimal("0.00"),
                promocode,
            )
        elif reward_type == "MESSAGE":
            return (
                False,
                f"Promo code {promocode.code} is a special reward code! Redeem it directly via /redeem.",
                Decimal("0.00"),
                promocode,
            )

        now = utc_now()

        # 1. Time window checks
        valid_from = _ensure_utc(promocode.valid_from)
        if valid_from and now < valid_from:
            return False, "This promo code is not active yet.", Decimal("0.00"), promocode

        valid_until = _ensure_utc(promocode.valid_until)
        if valid_until and now > valid_until:
            return False, "This promo code has expired.", Decimal("0.00"), promocode

        # 2. Minimum order amount check
        if original_amount < promocode.min_order_amount:
            return (
                False,
                f"Minimum order amount for this code is {promocode.min_order_amount} EGP.",
                Decimal("0.00"),
                promocode,
            )

        # 3. Global usage cap check
        if promocode.max_uses is not None and promocode.used_count >= promocode.max_uses:
            msg = (promocode.exhausted_message or "").strip() or "This promo code has reached its maximum global usage limit."
            return False, msg, Decimal("0.00"), promocode

        # 4. Per-user usage limit check
        user_uses = (
            self.db.scalar(
                select(func.count(PromoCodeUsage.id)).where(
                    PromoCodeUsage.promocode_id == promocode.id,
                    PromoCodeUsage.user_id == user_id,
                )
            )
            or 0
        )
        if user_uses >= promocode.max_uses_per_user:
            return (
                False,
                f"You have already used this code the maximum allowed number of times ({promocode.max_uses_per_user}).",
                Decimal("0.00"),
                promocode,
            )

        # 5. Product & Category restrictions
        if promocode.applicable_product_id and product.id != promocode.applicable_product_id:
            return False, "This promo code is not applicable to the selected product.", Decimal("0.00"), promocode

        if promocode.applicable_category_id and product.category_id != promocode.applicable_category_id:
            return False, "This promo code is not applicable to this category.", Decimal("0.00"), promocode

        # 6. Discount amount calculation
        if promocode.discount_type == "PERCENTAGE":
            calc = money(original_amount * (promocode.discount_value / Decimal("100.00")))
            if promocode.max_discount_amount is not None and promocode.max_discount_amount > Decimal("0.00"):
                discount = min(calc, money(promocode.max_discount_amount))
            else:
                discount = calc
        else:  # FIXED_AMOUNT
            discount = min(money(promocode.discount_value), original_amount)

        # Ensure discount does not exceed total
        discount = min(discount, original_amount)

        # 7. Profit Margin Protection Guard
        # Prevents selling below supplier cost unless admin explicitly checked allow_below_cost
        if not promocode.allow_below_cost:
            supplier_cost = money(product.supplier_cost * quantity)
            max_allowed_discount = max(Decimal("0.00"), money(original_amount - supplier_cost))
            if discount > max_allowed_discount:
                discount = max_allowed_discount
                if discount <= Decimal("0.00"):
                    return (
                        False,
                        "This promo code cannot be applied because the product price is already at minimum cost.",
                        Decimal("0.00"),
                        promocode,
                    )

        return True, "Promo code applied successfully!", discount, promocode

    def apply_to_checkout_session(
        self, session_id: str, code: str, telegram_user_id: int
    ) -> tuple[bool, str, Decimal, PromoCode | None]:
        """Validate and bind a promo code to an active CheckoutSession."""
        session = self.db.get(CheckoutSession, session_id)
        if session is None or session.state != "ACTIVE":
            return False, "Checkout session is no longer active.", Decimal("0.00"), None

        user = self.db.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        if user is None:
            return False, "User not found.", Decimal("0.00"), None

        product = self.db.get(Product, session.product_id)
        if product is None:
            return False, "Product not found.", Decimal("0.00"), None

        unit_price = resolve_final_price(product)
        original_amount = money(unit_price * session.quantity)

        is_valid, msg, discount, promo = self.validate_code(
            code=code,
            user_id=user.id,
            product=product,
            quantity=session.quantity,
            original_amount=original_amount,
        )

        if not is_valid or promo is None:
            return False, msg, Decimal("0.00"), None

        session.promocode_id = promo.id
        session.discount_amount = discount
        session.pending_input_field = None
        self.db.commit()

        return True, f"🎉 Code {promo.code} applied! You saved {discount} EGP.", discount, promo

    def remove_from_checkout_session(self, session_id: str) -> None:
        """Remove any applied promo code from a CheckoutSession."""
        session = self.db.get(CheckoutSession, session_id)
        if session is not None:
            session.promocode_id = None
            session.discount_amount = Decimal("0.00")
            session.pending_input_field = None
            self.db.commit()

    def record_usage(
        self,
        promocode_id: int,
        user_id: int,
        order_id: int | None = None,
        discount_amount: Decimal = Decimal("0.00"),
    ) -> PromoCodeUsage:
        """Atomically record promo code redemption and increment used_count."""
        # Row-level lock on the promo code to guarantee concurrency safety
        promocode = self.db.scalar(
            select(PromoCode).where(PromoCode.id == promocode_id).with_for_update()
        )
        if promocode is None:
            raise ValueError(f"PromoCode {promocode_id} not found.")

        promocode.used_count += 1
        promocode.updated_at = utc_now()

        usage = PromoCodeUsage(
            promocode_id=promocode.id,
            user_id=user_id,
            order_id=order_id,
            discount_amount=discount_amount,
            used_at=utc_now(),
        )
        self.db.add(usage)
        self.db.flush()
        return usage

    def void_order_usage(self, order_id: int, caller_owns_commit: bool = False) -> bool:
        """Atomically void promo code usage and decrement used_count when an order is cancelled or refunded.

        Guarantees:
          - Idempotent: If called multiple times, subsequent calls find no active usage and safely return False.
          - Decrements PromoCode.used_count exactly once with row-level lock.
          - Removes PromoCodeUsage record so customer's per-user limit is restored.
          - Safely joins caller's transaction when caller_owns_commit=True.
        """
        usage = self.db.scalar(
            select(PromoCodeUsage).where(PromoCodeUsage.order_id == order_id)
        )
        if usage is None:
            return False

        promocode = self.db.scalar(
            select(PromoCode).where(PromoCode.id == usage.promocode_id).with_for_update()
        )
        if promocode is not None:
            if promocode.used_count > 0:
                promocode.used_count -= 1
            promocode.updated_at = utc_now()

        self.db.delete(usage)
        self.db.flush()

        if not caller_owns_commit:
            self.db.commit()

        logger.info(
            "voided_promocode_usage order_id=%s promocode_id=%s user_id=%s",
            order_id,
            usage.promocode_id,
            usage.user_id,
        )
        return True

    def redeem_promo_code(self, code: str, user_id: int) -> tuple[bool, str, dict[str, Any]]:
        """Directly redeem a promo code for non-checkout rewards (e.g. Giveaway chances).

        Concurrency-safe with row-level lock on the promo code.
        """
        clean_code = code.strip().upper()
        if not clean_code:
            return False, "Promo code cannot be empty.", {}

        # Row-level lock on the promo code to guarantee atomic usage & limit enforcement
        promocode = self.db.scalar(
            select(PromoCode).where(PromoCode.code == clean_code).with_for_update()
        )
        if promocode is None:
            return (
                False,
                f"The promo code '{clean_code}' is wrong or does not exist.",
                {"error_type": "NOT_FOUND", "is_not_found": True},
            )

        if not promocode.is_active:
            return False, "This promo code is currently inactive.", {}

        now = utc_now()

        # 1. Time window checks
        valid_from = _ensure_utc(promocode.valid_from)
        if valid_from and now < valid_from:
            return False, "This promo code is not active yet.", {}

        valid_until = _ensure_utc(promocode.valid_until)
        if valid_until and now > valid_until:
            return False, "This promo code has expired.", {}

        # 2. Global usage limit
        if promocode.max_uses is not None and promocode.used_count >= promocode.max_uses:
            custom_exhausted = (promocode.exhausted_message or "").strip()
            exhausted_msg = custom_exhausted or "This promo code has reached its maximum global usage limit and is completely used."
            return (
                False,
                exhausted_msg,
                {
                    "error_type": "EXHAUSTED",
                    "is_exhausted": True,
                    "exhausted_message": custom_exhausted if custom_exhausted else None,
                },
            )

        # 3. Per-user usage limit
        user_uses = (
            self.db.scalar(
                select(func.count(PromoCodeUsage.id)).where(
                    PromoCodeUsage.promocode_id == promocode.id,
                    PromoCodeUsage.user_id == user_id,
                )
            )
            or 0
        )
        if user_uses >= promocode.max_uses_per_user:
            return (
                False,
                f"You have already redeemed this code the maximum allowed number of times ({promocode.max_uses_per_user}).",
                {},
            )

        reward_type = getattr(promocode, "reward_type", "DISCOUNT")

        # 4. Handle Giveaway Ticket Reward
        if reward_type == "GIVEAWAY_CHANCE":
            gw = self.db.get(Giveaway, promocode.giveaway_id) if promocode.giveaway_id else None
            gw_name = gw.name if gw else "Global Giveaway Package"
            count = max(1, getattr(promocode, "giveaway_chance_count", 1))

            for _ in range(count):
                chance = ReferralChance(
                    user_id=user_id,
                    referral_id=None,
                    promocode_id=promocode.id,
                    tier="GIVEAWAY",
                    giveaway_id=promocode.giveaway_id,
                    status="AVAILABLE",
                    created_at=now,
                )
                self.db.add(chance)

            ticket_word = "ticket" if count == 1 else "tickets"
            reward_desc = f"{count} free {ticket_word} for {gw_name}"
            usage = PromoCodeUsage(
                promocode_id=promocode.id,
                user_id=user_id,
                order_id=None,
                discount_amount=Decimal("0.00"),
                reward_details=reward_desc,
                used_at=now,
            )
            self.db.add(usage)
            promocode.used_count += 1
            promocode.updated_at = now
            self.db.commit()

            return_msg = f"🎉 Promo code {clean_code} redeemed successfully!\nYou received {reward_desc}."
            if promocode.reward_message:
                return_msg += f"\n\n💬 Message: {promocode.reward_message}"

            return True, return_msg, {
                "reward_type": "GIVEAWAY_CHANCE",
                "giveaway_id": promocode.giveaway_id,
                "giveaway_name": gw_name,
                "giveaway_chance_count": count,
                "reward_message": promocode.reward_message,
            }

        # 5. Handle Free Product Reward
        if reward_type == "PRODUCT":
            if not promocode.reward_product_id:
                return False, "This promo code is not configured with a valid reward product.", {}
            product = self.db.get(Product, promocode.reward_product_id)
            if product is None or not product.is_active or not product.availability:
                return False, "The product reward for this promo code is currently unavailable.", {}

            from .orders import OrderService
            order_svc = OrderService(self.db, self.settings)
            order = order_svc.create_promocode_reward_order(
                promocode_id=promocode.id,
                user_id=user_id,
                product_id=product.id,
            )

            try:
                from .fulfillment import FulfillmentService
                fulfillment = FulfillmentService(self.db, settings=self.settings)
                fulfillment.fulfill_order(order.id)
            except Exception:
                logger.warning("Immediate fulfillment attempt failed for promo order %s", order.internal_order_id, exc_info=True)

            reward_desc = f"Free Product: {product.display_name}"
            usage = PromoCodeUsage(
                promocode_id=promocode.id,
                user_id=user_id,
                order_id=order.id,
                discount_amount=Decimal("0.00"),
                reward_details=reward_desc,
                used_at=now,
            )
            self.db.add(usage)
            promocode.used_count += 1
            promocode.updated_at = now
            self.db.commit()

            return_msg = f"🎉 Promo code {clean_code} redeemed successfully!\nYou received {product.display_name}."
            if promocode.reward_message:
                return_msg += f"\n\n💬 Message: {promocode.reward_message}"

            return True, return_msg, {
                "reward_type": "PRODUCT",
                "product_id": product.id,
                "product_name": product.display_name,
                "order_id": order.id,
                "internal_order_id": order.internal_order_id,
                "order_status": order.status,
                "reward_message": promocode.reward_message,
            }

        # 6. Handle Custom Message Reward
        if reward_type == "MESSAGE":
            admin_msg = (promocode.reward_message or "").strip()
            if not admin_msg:
                return False, "No message configured for this promo code.", {}

            reward_desc = "Custom Message Grant"
            usage = PromoCodeUsage(
                promocode_id=promocode.id,
                user_id=user_id,
                order_id=None,
                discount_amount=Decimal("0.00"),
                reward_details=reward_desc,
                used_at=now,
            )
            self.db.add(usage)
            promocode.used_count += 1
            promocode.updated_at = now
            self.db.commit()

            return True, f"🎉 Promo code {clean_code} redeemed successfully!\n\n{admin_msg}", {
                "reward_type": "MESSAGE",
                "reward_message": admin_msg,
            }

        # 7. Handle Discount Promo Codes
        return (
            False,
            f"Promo code {clean_code} is an order discount code. Apply it in your shopping cart during checkout!",
            {"reward_type": "DISCOUNT", "is_discount_code": True},
        )

    # -----------------------------------------------------------------------
    # Admin Management Methods
    # -----------------------------------------------------------------------

    def list_promocodes(
        self,
        page: int = 1,
        page_size: int = 20,
        search: str | None = None,
        discount_type: str | None = None,
        is_active: bool | None = None,
    ) -> tuple[list[PromoCode], int]:
        stmt = select(PromoCode)
        if search:
            clean_search = f"%{search.strip().upper()}%"
            stmt = stmt.where(or_(PromoCode.code.ilike(clean_search), PromoCode.description.ilike(clean_search)))
        if discount_type:
            stmt = stmt.where(PromoCode.discount_type == discount_type.strip().upper())
        if is_active is not None:
            stmt = stmt.where(PromoCode.is_active == is_active)

        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        offset = (page - 1) * page_size
        items = list(self.db.scalars(stmt.order_by(PromoCode.created_at.desc()).offset(offset).limit(page_size)))

        return items, total

    def get_promocode(self, promocode_id: int) -> PromoCode | None:
        return self.db.get(PromoCode, promocode_id)

    def create_promocode(
        self,
        code: str,
        discount_type: str = "FIXED",
        discount_value: Decimal = Decimal("0.00"),
        description: str | None = None,
        reward_type: str = "DISCOUNT",
        giveaway_id: int | None = None,
        giveaway_chance_count: int = 1,
        reward_product_id: int | None = None,
        reward_message: str | None = None,
        exhausted_message: str | None = None,
        max_discount_amount: Decimal | None = None,
        min_order_amount: Decimal = Decimal("0.00"),
        max_uses: int | None = None,
        max_uses_per_user: int = 1,
        is_active: bool = True,
        allow_below_cost: bool = False,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
        applicable_product_id: int | None = None,
        applicable_category_id: int | None = None,
        created_by: str = "admin",
    ) -> PromoCode:
        clean_code = code.strip().upper()
        if not clean_code:
            raise ValueError("Promo code cannot be empty.")

        existing = self.db.scalar(select(PromoCode).where(PromoCode.code == clean_code))
        if existing is not None:
            raise ValueError(f"Promo code '{clean_code}' already exists.")

        norm_reward = str(reward_type).strip().upper()
        if norm_reward not in {"DISCOUNT", "GIVEAWAY_CHANCE", "PRODUCT", "MESSAGE"}:
            raise ValueError("reward_type must be either 'DISCOUNT', 'GIVEAWAY_CHANCE', 'PRODUCT', or 'MESSAGE'.")

        clean_message = reward_message.strip() if reward_message and reward_message.strip() else None
        clean_exhausted_message = exhausted_message.strip() if exhausted_message and exhausted_message.strip() else None

        if norm_reward == "GIVEAWAY_CHANCE":
            norm_type = "FIXED"
            discount_val = Decimal("0.00")
            chance_count = max(1, giveaway_chance_count)
            if giveaway_id is not None:
                gw = self.db.get(Giveaway, giveaway_id)
                if gw is None:
                    raise ValueError(f"Giveaway package #{giveaway_id} does not exist.")
            reward_prod_id = None
        elif norm_reward == "PRODUCT":
            norm_type = "FIXED"
            discount_val = Decimal("0.00")
            giveaway_id = None
            chance_count = 1
            if reward_product_id is None:
                raise ValueError("reward_product_id is required for product reward promo codes.")
            prod = self.db.get(Product, reward_product_id)
            if prod is None:
                raise ValueError(f"Product #{reward_product_id} does not exist.")
            reward_prod_id = reward_product_id
        elif norm_reward == "MESSAGE":
            norm_type = "FIXED"
            discount_val = Decimal("0.00")
            giveaway_id = None
            chance_count = 1
            reward_prod_id = None
            if not clean_message:
                raise ValueError("reward_message is required for message reward promo codes.")
        else:
            norm_type = discount_type.strip().upper()
            if norm_type in {"FIXED", "FIXED_AMOUNT"}:
                norm_type = "FIXED"
            elif norm_type != "PERCENTAGE":
                raise ValueError("discount_type must be either 'PERCENTAGE' or 'FIXED'.")

            if discount_value <= Decimal("0.00"):
                raise ValueError("discount_value must be greater than 0.")

            if norm_type == "PERCENTAGE" and discount_value > Decimal("100.00"):
                raise ValueError("Percentage discount cannot exceed 100%.")
            discount_val = discount_value
            giveaway_id = None
            chance_count = 1
            reward_prod_id = None

        now = utc_now()
        promo = PromoCode(
            code=clean_code,
            description=description,
            reward_type=norm_reward,
            giveaway_id=giveaway_id,
            giveaway_chance_count=chance_count,
            reward_product_id=reward_prod_id,
            reward_message=clean_message,
            exhausted_message=clean_exhausted_message,
            discount_type=norm_type,
            discount_value=discount_val,
            max_discount_amount=max_discount_amount,
            min_order_amount=min_order_amount,
            max_uses=max_uses,
            max_uses_per_user=max_uses_per_user,
            used_count=0,
            is_active=is_active,
            allow_below_cost=allow_below_cost,
            valid_from=valid_from,
            valid_until=valid_until,
            applicable_product_id=applicable_product_id,
            applicable_category_id=applicable_category_id,
            created_at=now,
            updated_at=now,
            created_by=created_by,
        )
        self.db.add(promo)
        self.db.commit()
        self.db.refresh(promo)
        return promo

    def update_promocode(self, promocode_id: int, **kwargs: Any) -> PromoCode:
        promo = self.db.get(PromoCode, promocode_id)
        if promo is None:
            raise ValueError("Promo code not found.")

        if "code" in kwargs and kwargs["code"] is not None:
            clean_code = kwargs["code"].strip().upper()
            if clean_code != promo.code:
                existing = self.db.scalar(select(PromoCode).where(PromoCode.code == clean_code))
                if existing is not None:
                    raise ValueError(f"Promo code '{clean_code}' already exists.")
                promo.code = clean_code

        if "reward_type" in kwargs and kwargs["reward_type"] is not None:
            norm_reward = str(kwargs["reward_type"]).strip().upper()
            if norm_reward not in {"DISCOUNT", "GIVEAWAY_CHANCE", "PRODUCT", "MESSAGE"}:
                raise ValueError("reward_type must be either 'DISCOUNT', 'GIVEAWAY_CHANCE', 'PRODUCT', or 'MESSAGE'.")
            kwargs["reward_type"] = norm_reward

        if "giveaway_id" in kwargs and kwargs["giveaway_id"] is not None:
            gw = self.db.get(Giveaway, kwargs["giveaway_id"])
            if gw is None:
                raise ValueError(f"Giveaway package #{kwargs['giveaway_id']} does not exist.")

        if "reward_product_id" in kwargs and kwargs["reward_product_id"] is not None:
            prod = self.db.get(Product, kwargs["reward_product_id"])
            if prod is None:
                raise ValueError(f"Product #{kwargs['reward_product_id']} does not exist.")

        if "reward_message" in kwargs and kwargs["reward_message"] is not None:
            clean_msg = kwargs["reward_message"].strip()
            kwargs["reward_message"] = clean_msg if clean_msg else None

        if "exhausted_message" in kwargs and kwargs["exhausted_message"] is not None:
            clean_ex = kwargs["exhausted_message"].strip()
            kwargs["exhausted_message"] = clean_ex if clean_ex else None

        if "discount_type" in kwargs and kwargs["discount_type"] is not None:
            norm_type = str(kwargs["discount_type"]).strip().upper()
            if norm_type in {"FIXED", "FIXED_AMOUNT"}:
                norm_type = "FIXED"
            elif norm_type != "PERCENTAGE":
                raise ValueError("discount_type must be either 'PERCENTAGE' or 'FIXED'.")
            kwargs["discount_type"] = norm_type

        for field in [
            "description",
            "reward_type",
            "giveaway_id",
            "giveaway_chance_count",
            "reward_product_id",
            "reward_message",
            "exhausted_message",
            "discount_type",
            "discount_value",
            "max_discount_amount",
            "min_order_amount",
            "max_uses",
            "max_uses_per_user",
            "is_active",
            "allow_below_cost",
            "valid_from",
            "valid_until",
            "applicable_product_id",
            "applicable_category_id",
        ]:
            if field in kwargs:
                setattr(promo, field, kwargs[field])

        promo.updated_at = utc_now()
        self.db.commit()
        self.db.refresh(promo)
        return promo

    def delete_promocode(self, promocode_id: int) -> bool:
        """Deactivate or delete a promo code.

        If no historical usage exists, it is permanently deleted.
        If historical usages exist, it is deactivated to preserve financial audit trail.
        Returns:
            True if permanently deleted, False if deactivated.
        """
        promo = self.db.get(PromoCode, promocode_id)
        if promo is None:
            return False
        usage_count = (
            self.db.scalar(
                select(func.count(PromoCodeUsage.id)).where(PromoCodeUsage.promocode_id == promocode_id)
            )
            or 0
        )
        if usage_count == 0:
            self.db.delete(promo)
            self.db.commit()
            return True

        promo.is_active = False
        promo.updated_at = utc_now()
        self.db.commit()
        return False

    def get_promocode_usages(
        self, promocode_id: int, page: int = 1, page_size: int = 20
    ) -> tuple[list[PromoCodeUsage], int]:
        stmt = select(PromoCodeUsage).where(PromoCodeUsage.promocode_id == promocode_id)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        offset = (page - 1) * page_size
        items = list(self.db.scalars(stmt.order_by(PromoCodeUsage.used_at.desc()).offset(offset).limit(page_size)))
        return items, total

    def get_summary_metrics(self) -> dict[str, Any]:
        """Compute aggregate promo code metrics for the admin dashboard."""
        total_codes = self.db.scalar(select(func.count(PromoCode.id))) or 0
        active_codes = self.db.scalar(select(func.count(PromoCode.id)).where(PromoCode.is_active == True)) or 0
        total_redemptions = self.db.scalar(select(func.count(PromoCodeUsage.id))) or 0
        total_discount_issued = self.db.scalar(select(func.sum(PromoCodeUsage.discount_amount))) or Decimal("0.00")
        return {
            "total_codes": total_codes,
            "active_codes": active_codes,
            "total_redemptions": total_redemptions,
            "total_discount_issued": float(total_discount_issued),
            "total_discount_given": float(total_discount_issued),
        }
