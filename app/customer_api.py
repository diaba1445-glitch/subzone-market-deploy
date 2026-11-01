"""app/customer_api.py

Customer-facing Telegram Mini App API routes.
Provides catalog browsing, live price resolution, promo code validation,
secure checkout with Egyptian mobile wallets, order status tracking,
fulfillment delivery results, and customer referral statistics.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .models import (
    Category,
    CustomerTicket,
    CustomerTicketBalance,
    Giveaway,
    GiveawayTicket,
    GiveawayWinner,
    LuckEvent,
    LuckEventAttempt,
    Order,
    Payment,
    Product,
    PromoCode,
    ReferralChance,
    User,
    UserWallet,
    WalletDeposit,
    WalletTransaction,
    WithdrawalRequest,
)
from .pricing import money
from .providers.base import ProviderError, ProviderNotConfigured
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .services.capacity import SupplierCapacityService
from .services.effective_capacity import EffectiveCapacityService
from .services.catalog import CatalogService, resolve_final_price
from .services.pricing_settings_service import PricingSettingsService
from .services.payment_methods_settings_service import PaymentMethodsSettingsService
from .services.customer_auth import (
    create_customer_session_token,
    get_current_customer,
    get_optional_customer,
    get_token_secret,
    validate_telegram_init_data,
)
from .services.giveaway_service import AttemptResultType, GiveawayService
from .services.notifications import NotificationService
from .services.orders import CheckoutError, OrderService
from .services.promocode_service import PromoCodeService
from .services.referral_service import ReferralService
from .i18n import resolve_lang
from .services.deposit_service import (
    DepositCooldownError,
    DepositConcurrentError,
    DepositError,
    DepositIdempotencyConflictError,
    DepositNotFoundError,
    DepositService,
    DepositStateError,
    InvalidDepositAmountError,
    InvalidDepositMethodError,
    InvalidDepositPhoneError,
)
from .services.wallet_service import (
    InsufficientFundsError,
    WalletError,
    WalletFrozenError,
    WalletService,
)
from .services.support_purchase import (
    create_support_purchase_inquiry,
    purchase_inquiry_reference,
    support_provider_availability_by_product,
    support_purchase_is_available,
    support_purchase_url,
)
from .telegram import get_bot_username
from .services.withdrawal_service import (
    ActiveWithdrawalExistsError,
    CooldownActiveError,
    DailyLimitExceededError,
    IdempotencyConflictError as WithdrawalIdempotencyConflictError,
    InvalidAmountError,
    InvalidCurrencyError,
    InvalidDestinationError,
    InvalidStateTransitionError,
    WithdrawalNotFoundError,
    WithdrawalService,
)
from .state_machine import OrderStatus
from .telegram_icons import get_product_custom_emoji_id, normalize_platform_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/market", tags=["Customer Market"])


def clean_telegram_markup(text: str | None) -> str | None:
    """Sanitize Telegram formatting tags (<tg-emoji>, <b>, <u>, <blockquote>, etc.) from descriptions."""
    if not text:
        return text
    # 1. Replace <tg-emoji emoji-id="...">EMOJI</tg-emoji> with just the inner emoji
    cleaned = re.sub(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", r"\1", text, flags=re.IGNORECASE | re.DOTALL)
    # 2. Remove standalone or unclosed tg-emoji tags
    cleaned = re.sub(r"</?tg-emoji[^>]*>", "", cleaned, flags=re.IGNORECASE)
    # 3. Strip HTML tags like <b>, </b>, <u>, </blockquote>, <pre>, <code>, etc.
    cleaned = re.sub(r"</?(?:b|u|i|strong|em|code|pre|s|strike|blockquote)[^>]*>", "", cleaned, flags=re.IGNORECASE)
    # 4. Convert <br> to newline
    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.IGNORECASE)
    # 5. Unescape standard HTML entities
    cleaned = (
        cleaned.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )
    return cleaned.strip()



# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(..., description="Raw window.Telegram.WebApp.initData string")


class CustomerProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None
    photo_url: str | None = None
    token: str


class MarketCategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    products_count: int = 0


class MarketProductItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_product_id: str
    name: str
    display_name: str
    description: str | None = None
    price: Decimal
    currency: str = "EGP"
    price_usdt: Decimal | None = None
    manual_usdt_price: Decimal | None = None
    category_id: int | None = None
    category_name: str | None = None
    duration: str | None = None
    delivery_type: str | None = None
    purchase_mode: str = "DIRECT"
    support_purchase_status: str = "AVAILABLE"
    fulfillment_source: str = "SUPPLIER"
    image_url: str | None = None
    in_stock: bool = True
    available_quantity: int = 99
    platform_key: str | None = None
    custom_emoji_id: str | None = None
    is_team_invite: bool = False
    is_featured: bool = False
    original_price: Decimal | None = None


class MarketProductDetailResponse(MarketProductItemResponse):
    instructions: str | None = None
    required_inputs: list[dict[str, Any]] = []


class SupportPurchaseInquiryRequest(BaseModel):
    product_id: int
    quantity: int = Field(default=1, ge=1, le=100)
    payment_method_unavailable: bool = False
    currency: Literal["EGP", "USD"] | None = None
    quoted_total: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


class SupportPurchaseInquiryResponse(BaseModel):
    id: int
    reference: str
    status: str
    support_url: str = ""
    created_at: datetime


class PromoValidateRequest(BaseModel):
    code: str
    product_id: int
    quantity: int = 1


class PromoValidateResponse(BaseModel):
    valid: bool
    message: str
    discount_amount: Decimal
    original_amount: Decimal
    final_amount: Decimal


class MarketCheckoutRequest(BaseModel):
    product_id: int
    quantity: int = Field(default=1, ge=1, le=100)
    wallet_method: str = Field(..., pattern=r"^(vf_cash|or_cash|et_cash|subzone_wallet|cryptobot)$")
    wallet_number: str | None = None
    promocode: str | None = None
    collected_inputs: dict[str, Any] = Field(default_factory=dict)

    @field_validator("wallet_number")
    @classmethod
    def validate_wallet_number(cls, v: str | None, info: ValidationInfo) -> str | None:
        wallet_method = info.data.get("wallet_method")
        if wallet_method in {"subzone_wallet", "cryptobot"}:
            return v or ""
        if not v or not re.fullmatch(r"^\d{11}$", v.strip()):
            raise ValueError("Wallet phone number must be exactly 11 digits")
        return v.strip()


class MarketCheckoutResponse(BaseModel):
    order_id: int
    internal_order_id: str
    status: str
    customer_amount: Decimal
    currency: str
    wallet_method: str
    wallet_number: str
    gateway_reference: str | None = None
    message: str
    instructions: str
    pay_url: str | None = None
    crypto_amount: Decimal | None = None
    crypto_currency: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    created_at: datetime


class MarketOrderSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_order_id: str
    product_id: int
    product_name: str
    quantity: int
    status: str
    customer_amount: Decimal
    currency: str
    wallet_method: str | None = None
    crypto_amount: Decimal | None = None
    crypto_currency: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    created_at: datetime
    is_fulfilled: bool = False


class MarketOrderDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_order_id: str
    product_id: int
    product_name: str
    quantity: int
    customer_price: Decimal
    customer_amount: Decimal
    discount_amount: Decimal
    currency: str
    status: str
    wallet_method: str | None = None
    wallet_number_last4: str | None = None
    gateway_reference: str | None = None
    delivery_codes: list[str] = []
    delivery_instructions: str | None = None
    is_fulfilled: bool = False
    payment_instructions: str | None = None
    failure_reason: str | None = None
    created_at: datetime
    payment_confirmed_at: datetime | None = None
    fulfilled_at: datetime | None = None
    crypto_amount: Decimal | None = None
    crypto_currency: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    pay_url: str | None = None


class MarketAccountResponse(BaseModel):
    user_id: int
    telegram_user_id: int
    username: str | None = None
    first_name: str | None = None
    language_code: str | None = "ar"
    orders_count: int = 0
    completed_orders_count: int = 0
    referral_code: str = ""
    referral_link: str = ""
    referrals_count: int = 0
    referral_reward_balance: Decimal = Decimal("0.00")
    available_silver_boxes: int = 0
    available_gold_boxes: int = 0
    available_giveaway_tickets: int = 0


class MarketConfigResponse(BaseModel):
    app_name: str
    app_version: str
    currency: str = "EGP"
    bot_username: str
    support_username: str
    support_url: str = ""
    miniapp_url: str
    wallets: list[dict[str, str]]
    effective_usd_to_egp_rate: Decimal | None = None
    rate_mode: str = "MANUAL"
    sha7nawy_enabled: bool = True
    sha7nawy_active: bool = False
    cryptobot_enabled: bool = False
    max_product_quantity: int = 10


class MarketGiveawaySummary(BaseModel):
    id: int
    name: str
    description: str | None = None
    prize_product_id: int | None = None
    prize_name: str
    prize_image_url: str | None = None
    ticket_count: int
    winner_count: int
    win_probability_percent: float
    status: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_winner: bool = False
    is_cooldown: bool = False
    remaining_cooldown_seconds: int = 0
    remaining_free_cooldown_seconds: int = 0
    remaining_bonus_cooldown_seconds: int = 0
    cooldown_seconds: int = 3600
    bonus_cooldown_seconds: int = 300
    available_chances: int = 0
    server_time: datetime | None = None


class MarketGiveawayDetailResponse(MarketGiveawaySummary):
    claimed_ticket_numbers: list[int] = []


class GiveawayPickRequest(BaseModel):
    ticket_number: int = Field(..., ge=1, le=100)


class GiveawayPickResponse(BaseModel):
    type: str  # WIN, LOSS, COOLDOWN_ACTIVE, ALREADY_CLAIMED, ALREADY_WON, EXPIRED_OR_ENDED
    message: str
    ticket_number: int
    remaining_cooldown_seconds: int = 0
    remaining_free_cooldown_seconds: int = 0
    remaining_bonus_cooldown_seconds: int = 0
    cooldown_seconds: int = 3600
    bonus_cooldown_seconds: int = 300
    attempt_type: str | None = None  # "FREE" | "BONUS"
    remaining_chances: int = 0
    prize_name: str | None = None
    winner_order_id: int | None = None
    server_time: datetime | None = None


class PromoRedeemRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)


class PromoRedeemResponse(BaseModel):
    ok: bool
    message: str
    reward_type: str | None = None
    reward_details: dict[str, Any] = {}


class LuckyBoxesResponse(BaseModel):
    available_silver: int = 0
    available_gold: int = 0
    friends_joined: int = 0
    friends_purchased: int = 0
    available_giveaway_tickets: int = 0


class OpenLuckyBoxRequest(BaseModel):
    tier: str = Field(..., pattern="^(SILVER|GOLD)$")
    box_number: int = Field(..., ge=1, le=3)


class OpenLuckyBoxResponse(BaseModel):
    ok: bool
    result: str  # "WIN" | "LOSS"
    tier: str
    box_number: int
    reward_details: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/auth/telegram", response_model=CustomerProfileResponse)
def authenticate_telegram_customer(
    body: TelegramAuthRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CustomerProfileResponse:
    """Validate Telegram WebApp initData string and establish customer session."""
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured")

    verified = validate_telegram_init_data(body.init_data, settings.telegram_bot_token)
    if not verified or not isinstance(verified.get("user"), dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Telegram WebApp authentication data",
        )

    user_dict = verified["user"]
    tg_id = user_dict.get("id")
    if not tg_id:
        raise HTTPException(status_code=400, detail="Missing user ID in Telegram data")

    order_svc = OrderService(db, settings)
    user = order_svc.upsert_user(
        telegram_user_id=int(tg_id),
        username=user_dict.get("username"),
        first_name=user_dict.get("first_name"),
        last_name=user_dict.get("last_name"),
        language_code=user_dict.get("language_code"),
    )

    token = create_customer_session_token(
        telegram_user_id=user.telegram_user_id,
        user_id=user.id,
        secret_key=get_token_secret(settings),
    )

    return CustomerProfileResponse(
        id=user.id,
        telegram_user_id=user.telegram_user_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        language_code=user.language_code or "ar",
        photo_url=user_dict.get("photo_url"),
        token=token,
    )

def _resolve_market_display_fx(db: Session, settings: Settings) -> tuple[Decimal, str]:
    pricing_svc = PricingSettingsService(db)
    effective_fx = pricing_svc.get_effective_fx_rate(settings)
    row = pricing_svc.get_current()
    rate_mode = (row.rate_mode if row else "MANUAL").upper()

    if rate_mode == "AUTO_LIVE" and effective_fx is None:
        try:
            from .services.exchange_rate_service import ExchangeRateService
            ExchangeRateService(db, settings).refresh_live_rate("system")
            effective_fx = pricing_svc.get_effective_fx_rate(settings)
            row = pricing_svc.get_current()
        except Exception as exc:
            logger.warning("on_demand_fx_refresh_failed: %s", exc)

        if effective_fx is None and row and row.live_usd_to_egp_rate is not None:
            effective_fx = money(row.live_usd_to_egp_rate + (row.admin_spread_egp or Decimal("0.00")))

    display_fx = effective_fx or (row.live_usd_to_egp_rate if row and row.live_usd_to_egp_rate else Decimal("50.00"))
    return display_fx, rate_mode


@router.get("/config", response_model=MarketConfigResponse)
def get_market_config(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MarketConfigResponse:
    """Public store configuration endpoint for the Telegram Mini App."""
    payment_methods = PaymentMethodsSettingsService(db).get_effective(settings)
    wallets = [
        {
            "id": "vf_cash",
            "name": "Vodafone Cash",
            "name_ar": "فودافون كاش",
            "color": "#e60000",
            "badge": "VF",
        },
        {
            "id": "or_cash",
            "name": "Orange Cash",
            "name_ar": "أورانج كاش",
            "color": "#ff7900",
            "badge": "OR",
        },
        {
            "id": "et_cash",
            "name": "Etisalat Cash",
            "name_ar": "اتصالات كاش",
            "color": "#78b833",
            "badge": "ET",
        },
    ]

    if not payment_methods.sha7nawy_active:
        wallets = []

    cb_enabled = payment_methods.cryptobot_active
    if cb_enabled:
        wallets.append(
            {
                "id": "cryptobot",
                "name": "CryptoBot (USDT)",
                "name_ar": "كريبتو بوت (USDT)",
                "color": "#0088cc",
                "badge": "USDT",
            }
        )

    display_fx, rate_mode = _resolve_market_display_fx(db, settings)

    support_handle = (settings.support_username or "").strip().lstrip("@")
    support_url = f"https://t.me/{support_handle}" if support_handle else ""
    return MarketConfigResponse(
        app_name=settings.app_name,
        app_version=settings.app_version,
        currency="EGP",
        bot_username=get_bot_username(settings),
        support_username=support_handle,
        support_url=support_url,
        miniapp_url=settings.get_effective_miniapp_url(),
        wallets=wallets,
        effective_usd_to_egp_rate=display_fx,
        rate_mode=rate_mode,
        sha7nawy_enabled=payment_methods.sha7nawy_enabled,
        sha7nawy_active=payment_methods.sha7nawy_active,
        cryptobot_enabled=cb_enabled,
        max_product_quantity=settings.max_product_quantity,
    )


@router.get("/categories", response_model=list[MarketCategoryResponse])
def get_market_categories(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[MarketCategoryResponse]:
    """List active categories with counts of store-visible, active products."""
    categories = list(
        db.scalars(
            select(Category)
            .where(Category.is_active.is_(True))
            .order_by(Category.name.asc())
        )
    )

    # Count visible products per category
    counts_query = (
        select(Product.category_id, func.count(Product.id))
        .where(
            Product.is_active.is_(True),
            Product.store_visible.is_(True),
        )
        .group_by(Product.category_id)
    )
    counts = dict(db.execute(counts_query).all())

    results = []
    for cat in categories:
        cnt = counts.get(cat.id, 0)
        results.append(
            MarketCategoryResponse(
                id=cat.id,
                slug=cat.slug,
                name=cat.name,
                products_count=cnt,
            )
        )
    return results


@router.get("/products", response_model=list[MarketProductItemResponse])
def get_market_products(
    category_id: int | None = Query(default=None),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[MarketProductItemResponse]:
    """List customer-visible products with live server-computed selling prices."""
    catalog_svc = CatalogService(db, settings=settings)
    # Phase 3: use EffectiveCapacityService so BINANCE_JIT products reflect
    # financial capacity (= 0 until Phase 4) in addition to supplier capacity.
    # PROVIDER_WALLET products: behavior identical to before.
    effective_svc = EffectiveCapacityService(db, settings)

    query = (
        select(Product)
        .where(
            Product.is_active.is_(True),
            Product.store_visible.is_(True),
        )
        .order_by(Product.display_order.asc(), Product.id.asc())
    )

    if category_id is not None:
        query = query.where(Product.category_id == category_id)

    products = list(db.scalars(query))

    # Apply search filter in memory for clean case-insensitive match
    if search and search.strip():
        term = search.strip().lower()
        products = [
            p
            for p in products
            if term in p.display_name.lower() or (p.description and term in p.description.lower())
        ]

    # Pre-fetch effective capacity (supplier + financial) for all products
    direct_products = [p for p in products if p.purchase_mode != "SUPPORT_ASSISTED"]
    capacities = effective_svc.get_effective_capacities(direct_products) if direct_products else {}
    support_provider_availability = support_provider_availability_by_product(
        db,
        [p for p in products if p.purchase_mode == "SUPPORT_ASSISTED"],
    )
    display_fx, _ = _resolve_market_display_fx(db, settings)

    results = []
    for p in products:
        cap = capacities.get(p.id)
        in_stock = cap.is_purchasable if cap else p.availability
        avail_qty = cap.effective_quantity if cap else (10 if in_stock else 0)
        effective_price = resolve_final_price(p)

        if p.manual_usdt_price is not None and p.manual_usdt_price > Decimal("0"):
            price_usdt = money(p.manual_usdt_price)
        elif display_fx is not None and display_fx > Decimal("0"):
            price_usdt = (effective_price / display_fx).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
        else:
            price_usdt = None

        meta = p.product_metadata or {}
        supplier_raw = meta.get("supplier_raw") or {}
        if p.fulfillment_source != "OWN_STOCK" and meta.get("stock_override") is not None:
            try:
                avail_qty = int(meta["stock_override"])
                in_stock = avail_qty > 0
            except (ValueError, TypeError):
                pass

        support_available: bool | None = None
        if p.purchase_mode == "SUPPORT_ASSISTED":
            # The admin toggle is additionally gated by the latest provider catalog
            # availability, but never by provider wallet balance.
            support_available = (
                p.support_purchase_status == "AVAILABLE"
                and support_provider_availability.get(p.id, bool(p.availability))
            )
            in_stock = support_available
            avail_qty = 10 if in_stock else 0

        is_team_invite = (
            str(supplier_raw.get("reseller_product_type") or "").lower() == "team_invite"
            or str(p.delivery_type or "").lower() == "team_invite"
        )

        image_url = p.broadcast_image_url or meta.get("image_url")
        platform_key = normalize_platform_name(p.display_name)
        custom_emoji_id = get_product_custom_emoji_id(p.display_name)

        results.append(
            MarketProductItemResponse(
                id=p.id,
                supplier_product_id=p.supplier_product_id,
                name=p.name,
                display_name=p.display_name,
                description=clean_telegram_markup(p.description),
                price=effective_price,
                currency=p.currency,
                price_usdt=price_usdt,
                manual_usdt_price=p.manual_usdt_price,
                category_id=p.category_id,
                category_name=p.category.name if p.category else None,
                duration=p.duration,
                delivery_type=p.delivery_type,
                purchase_mode=p.purchase_mode,
                support_purchase_status=(
                    ("AVAILABLE" if support_available else "SOLD_OUT")
                    if support_available is not None
                    else p.support_purchase_status
                ),
                fulfillment_source=p.fulfillment_source,
                image_url=image_url,
                in_stock=in_stock,
                available_quantity=avail_qty,
                platform_key=platform_key,
                custom_emoji_id=custom_emoji_id,
                is_team_invite=is_team_invite,
                is_featured=p.is_featured,
                original_price=p.original_price,
            )
        )

    results.sort(
        key=lambda item: 0
        if (item.in_stock and item.available_quantity > 0)
        else 1
    )

    return results


@router.get("/products/{product_id}", response_model=MarketProductDetailResponse)
def get_market_product_details(
    product_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MarketProductDetailResponse:
    """Retrieve full product details including instructions and required buyer inputs."""
    product = db.get(Product, product_id)
    if not product or not product.is_active or not product.store_visible:
        raise HTTPException(status_code=404, detail="Product not found or unavailable")

    # Phase 3: use EffectiveCapacityService for consistent effective inventory.
    if product.purchase_mode == "SUPPORT_ASSISTED":
        in_stock = support_purchase_is_available(db, product)
        avail_qty = 10 if in_stock else 0
    else:
        effective_svc = EffectiveCapacityService(db, settings)
        cap = effective_svc.get_effective_capacity(product, live=False)
        in_stock = cap.is_purchasable if cap else product.availability
        avail_qty = cap.effective_quantity if cap else (99 if in_stock else 0)
    effective_price = resolve_final_price(product)

    meta = product.product_metadata or {}
    supplier_raw = meta.get("supplier_raw") or {}
    if product.fulfillment_source != "OWN_STOCK" and meta.get("stock_override") is not None:
        try:
            avail_qty = int(meta["stock_override"])
            in_stock = avail_qty > 0
        except (ValueError, TypeError):
            pass
    if product.purchase_mode == "SUPPORT_ASSISTED":
        in_stock = support_purchase_is_available(db, product)
        avail_qty = 10 if in_stock else 0

    is_team_invite = (
        str(supplier_raw.get("reseller_product_type") or "").lower() == "team_invite"
        or str(product.delivery_type or "").lower() == "team_invite"
    )

    # Collect required inputs schema (e.g. Email for team invite)
    required_inputs: list[dict[str, Any]] = []
    if is_team_invite and product.purchase_mode != "SUPPORT_ASSISTED":
        required_inputs.append(
            {
                "field": "email",
                "label": "Account Email Address (بريد الحساب)",
                "type": "email",
                "required": True,
                "placeholder": "yourname@example.com",
                "description": "Enter the email associated with your account to receive the team invitation link.",
            }
        )

    instructions = meta.get("instructions") or meta.get("activation_instructions")

    display_fx, _ = _resolve_market_display_fx(db, settings)
    if product.manual_usdt_price is not None and product.manual_usdt_price > Decimal("0"):
        price_usdt = money(product.manual_usdt_price)
    elif display_fx is not None and display_fx > Decimal("0"):
        price_usdt = (effective_price / display_fx).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    else:
        price_usdt = None

    return MarketProductDetailResponse(
        id=product.id,
        supplier_product_id=product.supplier_product_id,
        name=product.name,
        display_name=product.display_name,
        description=clean_telegram_markup(product.description),
        price=effective_price,
        currency=product.currency,
        price_usdt=price_usdt,
        manual_usdt_price=product.manual_usdt_price,
        category_id=product.category_id,
        category_name=product.category.name if product.category else None,
        duration=product.duration,
        delivery_type=product.delivery_type,
        purchase_mode=product.purchase_mode,
        support_purchase_status=(
            ("AVAILABLE" if in_stock else "SOLD_OUT")
            if product.purchase_mode == "SUPPORT_ASSISTED"
            else product.support_purchase_status
        ),
        fulfillment_source=product.fulfillment_source,
        image_url=product.broadcast_image_url or meta.get("image_url"),
        in_stock=in_stock,
        available_quantity=avail_qty,
        platform_key=normalize_platform_name(product.display_name),
        custom_emoji_id=get_product_custom_emoji_id(product.display_name),
        is_team_invite=is_team_invite,
        is_featured=product.is_featured,
        original_price=product.original_price,
        instructions=instructions,
        required_inputs=required_inputs,
    )


@router.post("/purchase-inquiries", response_model=SupportPurchaseInquiryResponse, status_code=status.HTTP_201_CREATED)
def create_market_purchase_inquiry(
    body: SupportPurchaseInquiryRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SupportPurchaseInquiryResponse:
    """Record an unpaid support-assisted purchase or unavailable-currency handoff."""
    product = db.get(Product, body.product_id)
    if product is None or not product.is_active or not product.store_visible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Support purchase is not available")
    if product.purchase_mode != "SUPPORT_ASSISTED" and not body.payment_method_unavailable:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Support purchase is not available")
    if body.payment_method_unavailable:
        if body.currency is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Currency is required for a payment support request.",
            )
        payment_methods = PaymentMethodsSettingsService(db).get_effective(settings)
        currency_method_available = (
            payment_methods.cryptobot_active
            if body.currency == "USD"
            else payment_methods.sha7nawy_active
        )
        if currency_method_available:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An online payment method is available for the selected currency.",
            )
    if body.quantity > settings.max_product_quantity:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Quantity must be between 1 and {settings.max_product_quantity}.",
        )
    if not support_purchase_is_available(db, product):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This product is currently sold out.",
        )
    if not (settings.support_username or "").strip().lstrip("@"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Support contact is currently unavailable.",
        )

    admin_note = None
    if body.payment_method_unavailable:
        admin_note = (
            f"Checkout support handoff. Selected currency: {body.currency}. "
            f"Displayed estimate: {body.quoted_total or 'not provided'} {body.currency}. "
            "Collect payment and arrange manual product delivery."
        )
    inquiry = create_support_purchase_inquiry(
        db,
        customer,
        product,
        body.quantity,
        admin_note=admin_note,
    )
    db.commit()
    db.refresh(inquiry)
    return SupportPurchaseInquiryResponse(
        id=inquiry.id,
        reference=purchase_inquiry_reference(inquiry.id),
        status=inquiry.status,
        support_url=support_purchase_url(settings.support_username, inquiry.id),
        created_at=inquiry.created_at,
    )


@router.post("/promocodes/validate", response_model=PromoValidateResponse)
def validate_promocode(
    body: PromoValidateRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PromoValidateResponse:
    """Validate a promo code for the authenticated customer and return computed discount."""
    product = db.get(Product, body.product_id)
    if not product or not product.is_active or not product.store_visible:
        return PromoValidateResponse(
            valid=False,
            message="Product is not available",
            discount_amount=Decimal("0.00"),
            original_amount=Decimal("0.00"),
            final_amount=Decimal("0.00"),
        )

    if product.purchase_mode == "SUPPORT_ASSISTED":
        return PromoValidateResponse(
            valid=False,
            message="Support will confirm the final price and any applicable discounts.",
            discount_amount=Decimal("0.00"),
            original_amount=Decimal("0.00"),
            final_amount=Decimal("0.00"),
        )

    unit_price = resolve_final_price(product)
    original_amount = money(unit_price * body.quantity)

    promosvc = PromoCodeService(db, settings)
    is_valid, msg, discount, promo = promosvc.validate_code(
        code=body.code.strip(),
        user_id=customer.id,
        product=product,
        quantity=body.quantity,
        original_amount=original_amount,
    )

    final_amount = max(Decimal("0.00"), money(original_amount - discount))
    return PromoValidateResponse(
        valid=is_valid,
        message=msg,
        discount_amount=money(discount),
        original_amount=original_amount,
        final_amount=final_amount,
    )


@router.post("/checkout", response_model=MarketCheckoutResponse)
def customer_checkout(
    body: MarketCheckoutRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MarketCheckoutResponse:
    """Create an order and initiate a mobile wallet payment request.

    Enforces server-computed pricing, profit margins, supplier capacity,
    and promo code validation.
    """
    order_svc = OrderService(db, settings)

    product = db.get(Product, body.product_id)
    if product is not None and product.purchase_mode == "SUPPORT_ASSISTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This product must be purchased through support.",
        )

    try:
        # 1. Start checkout session (enforces profitability + capacity guards)
        session = order_svc.start_checkout(
            telegram_user_id=customer.telegram_user_id,
            product_id=body.product_id,
            quantity=body.quantity,
        )

        # 2. Attach validated wallet method
        order_svc.set_checkout_payment_details(session.id, body.wallet_method)

        # 3. Attach validated promocode if supplied
        if body.promocode and body.promocode.strip():
            promo = db.scalar(select(PromoCode).where(PromoCode.code == body.promocode.strip().upper()))
            if promo:
                session.promocode_id = promo.id
                db.commit()

        # 4. Attach buyer inputs (e.g. Email for team invite)
        if body.collected_inputs:
            session.collected_inputs = dict(body.collected_inputs)
            db.commit()

        if body.wallet_method == "subzone_wallet":
            # Direct Wallet Checkout Path (One atomic DB transaction, Rank 1 -> 2 -> 5 -> 9)
            order, payment = order_svc.checkout_with_wallet(session.id)
            if order.fulfillment_source == "OWN_STOCK":
                from .services.fulfillment import FulfillmentService

                try:
                    order = FulfillmentService(db, settings=settings).fulfill_order(order.id)
                except Exception:
                    logger.exception("own_stock_wallet_fulfillment_deferred order_id=%s", order.internal_order_id)
                    db.rollback()
                    order = db.get(Order, order.id) or order
            return MarketCheckoutResponse(
                order_id=order.id,
                internal_order_id=order.internal_order_id,
                status=order.status,
                customer_amount=payment.amount,
                currency=payment.currency,
                wallet_method=body.wallet_method,
                wallet_number="SUBZONE_WALLET",
                gateway_reference=None,
                message=(
                    "تم الدفع والتسليم بنجاح من رصيد محفظتك."
                    if order.status == OrderStatus.FULFILLED.value
                    else "تم الدفع بنجاح من رصيد محفظتك وطلبك قيد التنفيذ."
                ),
                instructions=(
                    "تم خصم قيمة الطلب وتسليم المنتج. يمكنك عرض تفاصيل التسليم في صفحة الطلب."
                    if order.status == OrderStatus.FULFILLED.value
                    else "تم خصم قيمة الطلب من محفظتك وتأكيد الدفع فوراً."
                ),
                created_at=order.created_at,
            )

        if body.wallet_method == "cryptobot":
            if not PaymentMethodsSettingsService(db).is_enabled("cryptobot", settings):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="CryptoBot payments are currently disabled.",
                )
            from .providers.cryptobot import CryptoBotProvider
            cryptobot_provider = CryptoBotProvider(settings)
            order = order_svc.create_order_from_checkout(session.id, "")
            order, payment, pay_url = order_svc.create_payment_request(order.id, "", cryptobot_provider)
            instructions = (
                f"يرجى فتح رابط الدفع عبر CryptoBot لتحويل {payment.crypto_amount} {payment.crypto_currency or 'USDT'}.\n"
                f"Please open the CryptoBot link to transfer {payment.crypto_amount} {payment.crypto_currency or 'USDT'}."
            )
            return MarketCheckoutResponse(
                order_id=order.id,
                internal_order_id=order.internal_order_id,
                status=order.status,
                customer_amount=payment.amount,
                currency=payment.currency,
                wallet_method=body.wallet_method,
                wallet_number="CRYPTOBOT",
                gateway_reference=payment.gateway_reference,
                message="CryptoBot invoice created.",
                instructions=instructions,
                pay_url=pay_url,
                crypto_amount=payment.crypto_amount,
                crypto_currency=payment.crypto_currency,
                exchange_rate_snapshot=payment.exchange_rate_snapshot,
                created_at=order.created_at,
            )

        # External Gateway Flow
        clean_phone = re.sub(r"\D", "", body.wallet_number or "")
        if len(clean_phone) != 11:
            raise HTTPException(status_code=400, detail="Wallet phone number must be exactly 11 digits")

        # 5. Create Order from checkout session
        order = order_svc.create_order_from_checkout(session.id, clean_phone)

        # 6. Request payment from payment provider
        payment_provider = Sha7nawyPaymentProvider(settings)
        order, payment, message = order_svc.create_payment_request(order.id, clean_phone, payment_provider)
        if order.fulfillment_source == "OWN_STOCK" and payment.status == "COMPLETED":
            from .services.fulfillment import FulfillmentService

            try:
                order = FulfillmentService(db, settings=settings).fulfill_order(order.id)
            except Exception:
                logger.exception("own_stock_gateway_fulfillment_deferred order_id=%s", order.internal_order_id)
                db.rollback()
                order = db.get(Order, order.id) or order

        wallet_names = {
            "vf_cash": "Vodafone Cash (فودافون كاش)",
            "or_cash": "Orange Cash (أورانج كاش)",
            "et_cash": "Etisalat Cash (اتصالات كاش)",
        }
        w_label = wallet_names.get(body.wallet_method, body.wallet_method)

        instructions = (
            (
                "تم تأكيد الدفع وتسليم المنتج. يمكنك عرض تفاصيل التسليم في صفحة الطلب."
                if order.status == OrderStatus.FULFILLED.value
                else f"يرجى فتح تطبيق المحفظة الخاص بك أو الموافقة على طلب الدفع بقيمة {payment.amount} {payment.currency}.\n"
                f"Please approve the payment request of {payment.amount} {payment.currency} on your {w_label} wallet."
            )
        )

        return MarketCheckoutResponse(
            order_id=order.id,
            internal_order_id=order.internal_order_id,
            status=order.status,
            customer_amount=payment.amount,
            currency=payment.currency,
            wallet_method=body.wallet_method,
            wallet_number=clean_phone,
            gateway_reference=payment.gateway_reference,
            message=message or "Payment request initiated successfully.",
            instructions=instructions,
            created_at=order.created_at,
        )
    except (InsufficientFundsError, WalletError, CheckoutError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("customer_checkout_failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Checkout failed: {exc}",
        ) from exc


@router.get("/orders", response_model=list[MarketOrderSummaryResponse])
def get_customer_orders(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> list[MarketOrderSummaryResponse]:
    """List orders for the authenticated customer."""
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == customer.id)
            .order_by(Order.created_at.desc())
            .limit(50)
        )
    )

    results = []
    for o in orders:
        p = o.payment
        results.append(
            MarketOrderSummaryResponse(
                id=o.id,
                internal_order_id=o.internal_order_id,
                product_id=o.product_id,
                product_name=o.product.display_name if o.product else "Subscription",
                quantity=o.quantity,
                status=o.status,
                customer_amount=o.customer_amount,
                currency=o.currency,
                wallet_method=p.wallet_method if p else None,
                crypto_amount=p.crypto_amount if p else None,
                crypto_currency=p.crypto_currency if p else None,
                exchange_rate_snapshot=p.exchange_rate_snapshot if p else None,
                created_at=o.created_at,
                is_fulfilled=(o.status == OrderStatus.FULFILLED.value),
            )
        )
    return results


@router.get("/orders/{order_id}", response_model=MarketOrderDetailResponse)
def get_customer_order_detail(
    order_id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> MarketOrderDetailResponse:
    """Retrieve detailed order receipt, status, and delivery result."""
    order = db.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == customer.id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    delivery_codes: list[str] = []
    delivery_instructions: str | None = None
    if order.status == OrderStatus.FULFILLED.value and order.delivery_result:
        codes = order.delivery_result.get("codes") or []
        delivery_codes = [str(c) for c in codes]
        raw_inst = order.delivery_result.get("delivery_instructions")
        delivery_instructions = str(raw_inst).strip() if raw_inst else None

    p = order.payment
    pay_url = None
    if p and p.wallet_method == "cryptobot" and p.raw_response:
        pay_url = p.raw_response.get("bot_invoice_url") or p.raw_response.get("pay_url")

    payment_instructions = None
    if order.status in {
        OrderStatus.PENDING_PAYMENT.value,
        OrderStatus.PAYMENT_CREATED.value,
        OrderStatus.PAYMENT_PENDING.value,
    }:
        if p and p.wallet_method == "cryptobot" and p.crypto_amount:
            payment_instructions = (
                f"طلب الدفع عبر CryptoBot بقيمة {p.crypto_amount} {p.crypto_currency or 'USDT'} قيد الانتظار. "
                "يرجى فتح رابط الفاتورة لإتمام الدفع."
            )
        else:
            amount = p.amount if p else order.customer_amount
            curr = order.currency
            payment_instructions = (
                f"طلب الدفع قيد الانتظار بقيمة {amount} {curr}. "
                "يرجى تأكيد المعاملة من محفظتك الإلكترونية."
            )

    return MarketOrderDetailResponse(
        id=order.id,
        internal_order_id=order.internal_order_id,
        product_id=order.product_id,
        product_name=order.product.display_name if order.product else "Subscription",
        quantity=order.quantity,
        customer_price=order.customer_price,
        customer_amount=order.customer_amount,
        discount_amount=order.discount_amount,
        currency=order.currency,
        status=order.status,
        wallet_method=p.wallet_method if p else None,
        wallet_number_last4=p.wallet_number_last4 if p else None,
        gateway_reference=p.gateway_reference if p else None,
        delivery_codes=delivery_codes,
        delivery_instructions=delivery_instructions,
        is_fulfilled=(order.status == OrderStatus.FULFILLED.value),
        payment_instructions=payment_instructions,
        failure_reason=order.failure_reason,
        created_at=order.created_at,
        payment_confirmed_at=order.payment_confirmed_at,
        fulfilled_at=order.fulfilled_at,
        crypto_amount=p.crypto_amount if p else None,
        crypto_currency=p.crypto_currency if p else None,
        exchange_rate_snapshot=p.exchange_rate_snapshot if p else None,
        pay_url=pay_url,
    )


@router.post("/orders/{order_id}/cancel")
def cancel_customer_order(
    order_id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Cancel an unpaid order."""
    order_svc = OrderService(db, settings)
    try:
        order, msg = order_svc.cancel_payment_request(order_id, customer.telegram_user_id)
        return {"ok": True, "message": msg, "status": order.status}
    except CheckoutError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/account", response_model=MarketAccountResponse)
def get_customer_account(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MarketAccountResponse:
    """Retrieve customer profile stats, orders count, and referral information."""
    orders_count = db.scalar(
        select(func.count(Order.id)).where(Order.user_id == customer.id)
    ) or 0
    completed_count = db.scalar(
        select(func.count(Order.id)).where(
            Order.user_id == customer.id,
            Order.status == OrderStatus.FULFILLED.value,
        )
    ) or 0

    ref_svc = ReferralService(db, settings)
    dash = ref_svc.get_user_dashboard(customer.telegram_user_id)

    bot_name = get_bot_username(settings)
    ref_link = f"https://t.me/{bot_name}?start=ref_{customer.telegram_user_id}"
    total_gw_tickets = sum(g.get("available_chances", 0) for g in dash.get("available_giveaways", []))

    return MarketAccountResponse(
        user_id=customer.id,
        telegram_user_id=customer.telegram_user_id,
        username=customer.username,
        first_name=customer.first_name,
        language_code=customer.language_code or "ar",
        orders_count=orders_count,
        completed_orders_count=completed_count,
        referral_code=str(customer.telegram_user_id),
        referral_link=ref_link,
        referrals_count=dash["friends_joined"],
        referral_reward_balance=Decimal(str(dash["friends_purchased"])),
        available_silver_boxes=dash["available_silver"],
        available_gold_boxes=dash["available_gold"],
        available_giveaway_tickets=total_gw_tickets,
    )


# ---------------------------------------------------------------------------
# Giveaways & Lucky Numbers Endpoints
# ---------------------------------------------------------------------------


@router.get("/giveaways", response_model=list[MarketGiveawaySummary])
def get_market_giveaways(
    customer: User = Depends(get_optional_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[MarketGiveawaySummary]:
    """List active giveaway campaigns and customer participation/cooldown status."""
    gw_svc = GiveawayService(db, settings)
    active_gws = gw_svc.get_active_giveaways()
    ref_svc = ReferralService(db, settings)

    results = []
    for gw in active_gws:
        prob = (gw.winner_count / gw.ticket_count) * 100 if gw.ticket_count > 0 else 0.0
        prize_name = gw.product.display_name if gw.product else gw.name
        prize_img = gw.product.broadcast_image_url if gw.product else None

        is_winner = False
        is_cooldown = False
        rem_free = 0
        rem_bonus = 0
        avail_chances = 0
        now_dt = datetime.now(UTC)

        if customer:
            participant = gw_svc.get_user_participation(gw.id, customer.id)
            if participant and participant.is_winner:
                is_winner = True
            rem_free, rem_bonus = gw_svc.get_remaining_cooldowns(gw.id, customer.id, now_dt)
            if rem_free > 0:
                is_cooldown = True
            avail_chances = ref_svc.get_available_giveaway_chances_count(customer.id, gw.id)

        results.append(
            MarketGiveawaySummary(
                id=gw.id,
                name=gw.name,
                description=clean_telegram_markup(gw.description),
                prize_product_id=gw.product_id,
                prize_name=prize_name,
                prize_image_url=prize_img,
                ticket_count=gw.ticket_count,
                winner_count=gw.winner_count,
                win_probability_percent=round(prob, 1),
                status=gw.status,
                starts_at=gw.starts_at,
                ends_at=gw.ends_at,
                is_winner=is_winner,
                is_cooldown=is_cooldown,
                remaining_cooldown_seconds=rem_free,
                remaining_free_cooldown_seconds=rem_free,
                remaining_bonus_cooldown_seconds=rem_bonus,
                cooldown_seconds=getattr(gw, "cooldown_seconds", 3600) or 3600,
                bonus_cooldown_seconds=getattr(gw, "bonus_cooldown_seconds", 300) if getattr(gw, "bonus_cooldown_seconds", None) is not None else 300,
                available_chances=avail_chances,
                server_time=now_dt,
            )
        )
    return results


@router.get("/giveaways/{giveaway_id}", response_model=MarketGiveawayDetailResponse)
def get_market_giveaway_detail(
    giveaway_id: int,
    customer: User = Depends(get_optional_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MarketGiveawayDetailResponse:
    """Detailed view of a giveaway campaign including claimed ticket numbers."""
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.get_giveaway(giveaway_id)
    if not gw or gw.status != "ACTIVE":
        raise HTTPException(status_code=404, detail="Giveaway not found or not active")

    prob = (gw.winner_count / gw.ticket_count) * 100 if gw.ticket_count > 0 else 0.0
    prize_name = gw.product.display_name if gw.product else gw.name
    prize_img = gw.product.broadcast_image_url if gw.product else None

    # Get claimed ticket numbers
    claimed_tickets = list(
        db.scalars(
            select(GiveawayTicket.number).where(
                GiveawayTicket.giveaway_id == gw.id,
                GiveawayTicket.claimed_by_user_id.isnot(None),
            )
        )
    )

    is_winner = False
    is_cooldown = False
    rem_free = 0
    rem_bonus = 0
    avail_chances = 0
    now_dt = datetime.now(UTC)

    if customer:
        ref_svc = ReferralService(db, settings)
        participant = gw_svc.get_user_participation(gw.id, customer.id)
        if participant and participant.is_winner:
            is_winner = True
        rem_free, rem_bonus = gw_svc.get_remaining_cooldowns(gw.id, customer.id, now_dt)
        if rem_free > 0:
            is_cooldown = True
        avail_chances = ref_svc.get_available_giveaway_chances_count(customer.id, gw.id)

    return MarketGiveawayDetailResponse(
        id=gw.id,
        name=gw.name,
        description=clean_telegram_markup(gw.description),
        prize_product_id=gw.product_id,
        prize_name=prize_name,
        prize_image_url=prize_img,
        ticket_count=gw.ticket_count,
        winner_count=gw.winner_count,
        win_probability_percent=round(prob, 1),
        status=gw.status,
        starts_at=gw.starts_at,
        ends_at=gw.ends_at,
        is_winner=is_winner,
        is_cooldown=is_cooldown,
        remaining_cooldown_seconds=rem_free,
        remaining_free_cooldown_seconds=rem_free,
        remaining_bonus_cooldown_seconds=rem_bonus,
        cooldown_seconds=getattr(gw, "cooldown_seconds", 3600) or 3600,
        bonus_cooldown_seconds=getattr(gw, "bonus_cooldown_seconds", 300) if getattr(gw, "bonus_cooldown_seconds", None) is not None else 300,
        available_chances=avail_chances,
        claimed_ticket_numbers=claimed_tickets,
        server_time=now_dt,
    )


@router.post("/giveaways/{giveaway_id}/pick", response_model=GiveawayPickResponse)
def pick_giveaway_ticket(
    giveaway_id: int,
    body: GiveawayPickRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> GiveawayPickResponse:
    """Submit a lucky ticket number attempt for an active giveaway."""
    gw_svc = GiveawayService(db, settings)
    result = gw_svc.process_ticket_attempt(giveaway_id, customer.id, body.ticket_number)

    prize_name = None
    winner_order_id = None
    if result.type == AttemptResultType.WIN:
        gw = gw_svc.get_giveaway(giveaway_id)
        prize_name = gw.product.display_name if gw and gw.product else (gw.name if gw else "Prize")
        winner_order_id = result.winner_id

    ref_svc = ReferralService(db, settings)
    rem_chances = ref_svc.get_available_giveaway_chances_count(customer.id, giveaway_id)
    now_dt = datetime.now(UTC)
    gw = gw_svc.get_giveaway(giveaway_id)

    return GiveawayPickResponse(
        type=result.type.value,
        message=result.message,
        ticket_number=body.ticket_number,
        remaining_cooldown_seconds=result.remaining_cooldown_seconds,
        remaining_free_cooldown_seconds=result.remaining_free_cooldown_seconds,
        remaining_bonus_cooldown_seconds=result.remaining_bonus_cooldown_seconds,
        cooldown_seconds=getattr(gw, "cooldown_seconds", 3600) or 3600 if gw else 3600,
        bonus_cooldown_seconds=getattr(gw, "bonus_cooldown_seconds", 300) if gw and getattr(gw, "bonus_cooldown_seconds", None) is not None else 300,
        attempt_type=result.attempt_type,
        remaining_chances=rem_chances,
        prize_name=prize_name,
        winner_order_id=winner_order_id,
        server_time=now_dt,
    )


# ---------------------------------------------------------------------------
# Standalone Promo & Gift Code Redemption
# ---------------------------------------------------------------------------


@router.post("/promocodes/redeem", response_model=PromoRedeemResponse)
def redeem_standalone_promocode(
    body: PromoRedeemRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PromoRedeemResponse:
    """Directly redeem a promo code / gift voucher for free products, tickets, or balance."""
    promosvc = PromoCodeService(db, settings)
    ok, msg, details = promosvc.redeem_promo_code(body.code, customer.id)
    rew_type = details.get("reward_type")
    return PromoRedeemResponse(
        ok=ok,
        message=msg,
        reward_type=rew_type,
        reward_details=details,
    )


# ---------------------------------------------------------------------------
# Lucky Mystery Boxes (Referral Rewards)
# ---------------------------------------------------------------------------


@router.get("/referrals/boxes", response_model=LuckyBoxesResponse)
def get_lucky_boxes(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LuckyBoxesResponse:
    """Retrieve available Silver & Gold mystery boxes count for customer."""
    ref_svc = ReferralService(db, settings)
    dash = ref_svc.get_user_dashboard(customer.telegram_user_id)
    total_gw_tickets = sum(g.get("available_chances", 0) for g in dash.get("available_giveaways", []))
    return LuckyBoxesResponse(
        available_silver=dash["available_silver"],
        available_gold=dash["available_gold"],
        friends_joined=dash["friends_joined"],
        friends_purchased=dash["friends_purchased"],
        available_giveaway_tickets=total_gw_tickets,
    )


@router.post("/referrals/boxes/open", response_model=OpenLuckyBoxResponse)
def open_lucky_box(
    body: OpenLuckyBoxRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OpenLuckyBoxResponse:
    """Open a mystery lucky box (Box 1, 2, or 3) from customer's Silver or Gold boxes."""
    chance = db.scalar(
        select(ReferralChance)
        .where(
            ReferralChance.user_id == customer.id,
            ReferralChance.tier == body.tier,
            ReferralChance.status == "AVAILABLE",
        )
        .order_by(ReferralChance.id.asc())
    )
    if not chance:
        raise HTTPException(status_code=400, detail=f"No available {body.tier.lower()} boxes to open.")

    ref_svc = ReferralService(db, settings)
    res = ref_svc.claim_chance(user_id=customer.id, chance_id=chance.id, chosen_box=body.box_number)

    return OpenLuckyBoxResponse(
        ok=True,
        result=res["result"],
        tier=res["tier"],
        box_number=body.box_number,
        reward_details=res["reward_details"],
    )


@router.get("/campaigns/active")
def get_active_campaign(
    customer: User | None = Depends(get_optional_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return current active promotional campaign with user ticket stats and won prizes."""
    from .services.campaign_service import CampaignService
    camp_svc = CampaignService(db, settings)
    data = camp_svc.get_active_campaign_for_customer(customer.id if customer else None)

    won_prizes: list[dict[str, Any]] = []
    if customer:
        from .models import CampaignPrize, CampaignWinner
        recent_wins = list(
            db.scalars(
                select(CampaignWinner)
                .where(CampaignWinner.user_id == customer.id)
                .order_by(CampaignWinner.created_at.desc())
                .limit(5)
            )
        )
        for win in recent_wins:
            prize = db.get(CampaignPrize, win.prize_id) if win.prize_id else None
            won_prizes.append({
                "winner_id": win.id,
                "campaign_id": win.campaign_id,
                "prize_title": prize.prize_title if prize else "Special Prize",
                "prize_image_url": prize.prize_image_url if prize else None,
                "claim_reference": win.claim_reference,
                "fulfillment_status": win.fulfillment_status,
                "claimed_at": win.claimed_at,
            })

    return {
        "campaign": data,
        "won_prizes": won_prizes,
    }


@router.get("/campaigns/history")
def get_customer_campaign_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Retrieve paginated historical campaigns for the authenticated customer.

    Returns completed/ended campaigns (DRAWN, ENDED) with user-specific
    ticket counts and draw results (WON, NOT_WINNER, NOT_DRAWN_NO_RESULT).
    Active/Draft/Scheduled/Drawing/Cancelled campaigns are excluded to avoid duplication and leakage.
    Uses batch loading to prevent N+1 queries.
    """
    from collections import defaultdict
    from .models import (
        Campaign,
        CampaignDraw,
        CampaignParticipant,
        CampaignPrize,
        CampaignWinner,
    )
    from .state_machine import CampaignStatus

    historical_statuses = [
        CampaignStatus.DRAWN.value,
        CampaignStatus.ENDED.value,
    ]

    total_count = (
        db.scalar(
            select(func.count(Campaign.id)).where(
                Campaign.status.in_(historical_statuses)
            )
        )
        or 0
    )

    offset = (page - 1) * page_size
    stmt = (
        select(Campaign)
        .where(Campaign.status.in_(historical_statuses))
        .order_by(Campaign.ends_at.desc(), Campaign.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    campaigns = list(db.scalars(stmt))

    if not campaigns:
        return {
            "items": [],
            "total": total_count,
            "page": page,
            "page_size": page_size,
            "has_more": False,
        }

    cids = [c.id for c in campaigns]

    # Batch load customer participant records for these campaigns
    parts = list(
        db.scalars(
            select(CampaignParticipant).where(
                CampaignParticipant.campaign_id.in_(cids),
                CampaignParticipant.user_id == customer.id,
            )
        )
    )
    part_map = {p.campaign_id: p.total_tickets for p in parts}

    # Batch load completed draws for these campaigns
    draws = list(
        db.scalars(
            select(CampaignDraw).where(CampaignDraw.campaign_id.in_(cids))
        )
    )
    draw_map = {d.campaign_id: d for d in draws}

    # Batch load customer winner records for these campaigns
    wins = list(
        db.scalars(
            select(CampaignWinner).where(
                CampaignWinner.campaign_id.in_(cids),
                CampaignWinner.user_id == customer.id,
            )
        )
    )
    win_map = {w.campaign_id: w for w in wins}

    # Batch load prizes for these campaigns
    prizes = list(
        db.scalars(
            select(CampaignPrize)
            .where(CampaignPrize.campaign_id.in_(cids))
            .order_by(CampaignPrize.rank.asc())
        )
    )
    prizes_map: dict[int, list[CampaignPrize]] = defaultdict(list)
    for p in prizes:
        prizes_map[p.campaign_id].append(p)

    # Batch load total campaign tickets for each campaign
    ticket_counts = list(
        db.execute(
            select(
                CampaignParticipant.campaign_id,
                func.coalesce(func.sum(CampaignParticipant.total_tickets), 0),
            )
            .where(CampaignParticipant.campaign_id.in_(cids))
            .group_by(CampaignParticipant.campaign_id)
        )
    )
    total_tickets_map = {cid: int(cnt) for cid, cnt in ticket_counts}

    items: list[dict[str, Any]] = []
    for c in campaigns:
        user_tickets = part_map.get(c.id, 0)
        draw = draw_map.get(c.id)
        winner = win_map.get(c.id)
        camp_prizes = prizes_map.get(c.id, [])

        # Determine authoritative result
        if c.status == CampaignStatus.DRAWN.value and draw and draw.status == "COMPLETED":
            result = "WON" if winner is not None else "NOT_WINNER"
        else:
            result = "NOT_DRAWN_NO_RESULT"

        won_prize_data = None
        if winner:
            prize = next((p for p in camp_prizes if p.id == winner.prize_id), None)
            if not prize and winner.prize_id:
                prize = db.get(CampaignPrize, winner.prize_id)
            won_prize_data = {
                "prize_title": prize.prize_title if prize else "Special Prize",
                "prize_image_url": prize.prize_image_url if prize else None,
                "winning_ticket_number": winner.winning_ticket_number,
                "claim_reference": winner.claim_reference,
                "fulfillment_status": winner.fulfillment_status,
                "claimed_at": winner.claimed_at,
            }

        items.append({
            "campaign_id": c.id,
            "title": c.title,
            "description": c.description,
            "banner_image_url": c.banner_image_url,
            "status": c.status,
            "starts_at": c.starts_at,
            "ends_at": c.ends_at,
            "user_tickets": user_tickets,
            "total_campaign_tickets": total_tickets_map.get(c.id, 0),
            "draw_status": draw.status if draw else None,
            "result": result,
            "prizes": [
                {
                    "rank": p.rank,
                    "prize_title": p.prize_title,
                    "prize_description": p.prize_description,
                    "prize_image_url": p.prize_image_url,
                    "winner_count": p.winner_count,
                }
                for p in camp_prizes
            ],
            "won_prize": won_prize_data,
        })

    return {
        "items": items,
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "has_more": offset + len(items) < total_count,
    }


@router.get("/campaigns/{campaign_id}")
def get_customer_campaign_detail(
    campaign_id: int,
    customer: User | None = Depends(get_optional_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Retrieve customer-safe details for a specific campaign (active or historical).

    Does NOT create a CampaignParticipant row merely from viewing details.
    Does NOT leak internal draw secrets, commit hashes, or other participants' data.
    """
    from .models import (
        Campaign,
        CampaignDraw,
        CampaignParticipant,
        CampaignPrize,
        CampaignRule,
        CampaignWinner,
    )
    from .state_machine import CampaignStatus

    campaign = db.get(Campaign, campaign_id)
    if not campaign or campaign.status in {
        CampaignStatus.DRAFT.value,
        CampaignStatus.SCHEDULED.value,
    }:
        raise HTTPException(status_code=404, detail="Campaign not found")

    user_tickets = 0
    ticket_share = 0.0
    winner_record = None

    total_tickets = (
        db.scalar(
            select(func.coalesce(func.sum(CampaignParticipant.total_tickets), 0)).where(
                CampaignParticipant.campaign_id == campaign_id
            )
        )
        or 0
    )

    if customer:
        part = db.scalar(
            select(CampaignParticipant).where(
                CampaignParticipant.campaign_id == campaign_id,
                CampaignParticipant.user_id == customer.id,
            )
        )
        if part:
            user_tickets = part.total_tickets
            if total_tickets > 0:
                ticket_share = round((user_tickets / total_tickets) * 100.0, 1)

        winner_record = db.scalar(
            select(CampaignWinner).where(
                CampaignWinner.campaign_id == campaign_id,
                CampaignWinner.user_id == customer.id,
            )
        )

    draw = db.scalar(select(CampaignDraw).where(CampaignDraw.campaign_id == campaign_id))

    # Determine customer result
    if campaign.status == CampaignStatus.DRAWN.value and draw and draw.status == "COMPLETED":
        result = "WON" if winner_record is not None else "NOT_WINNER"
    else:
        result = "NOT_DRAWN_NO_RESULT"

    prizes = list(
        db.scalars(
            select(CampaignPrize)
            .where(CampaignPrize.campaign_id == campaign_id)
            .order_by(CampaignPrize.rank.asc())
        )
    )

    rules = list(
        db.scalars(
            select(CampaignRule).where(
                CampaignRule.campaign_id == campaign_id,
                CampaignRule.is_active == True,
            )
        )
    )

    won_prize_data = None
    if winner_record:
        prize = db.get(CampaignPrize, winner_record.prize_id) if winner_record.prize_id else None
        won_prize_data = {
            "prize_title": prize.prize_title if prize else "Special Prize",
            "prize_image_url": prize.prize_image_url if prize else None,
            "winning_ticket_number": winner_record.winning_ticket_number,
            "claim_reference": winner_record.claim_reference,
            "fulfillment_status": winner_record.fulfillment_status,
            "claimed_at": winner_record.claimed_at,
        }

    from .services.campaign_service import _ensure_utc, utc_now
    now = utc_now()
    ends_at_utc = _ensure_utc(campaign.ends_at)
    remaining_seconds = (
        max(0, int((ends_at_utc - now).total_seconds()))
        if campaign.status == CampaignStatus.ACTIVE.value and ends_at_utc
        else 0
    )

    return {
        "id": campaign.id,
        "campaign_id": campaign.id,
        "title": campaign.title,
        "description": campaign.description,
        "banner_image_url": campaign.banner_image_url,
        "status": campaign.status,
        "starts_at": campaign.starts_at,
        "ends_at": campaign.ends_at,
        "remaining_seconds": remaining_seconds,
        "user_tickets": user_tickets,
        "ticket_share_percent": ticket_share,
        "total_campaign_tickets": int(total_tickets),
        "draw_status": draw.status if draw else None,
        "result": result,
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
        "won_prize": won_prize_data,
    }


# ---------------------------------------------------------------------------
# Luck Events & Wallet Economy v2.7 — Phase 4
# ---------------------------------------------------------------------------

from datetime import UTC
from .security import RateLimiter
from .services.luck_notifications import enqueue_luck_win_notification, enqueue_luck_loss_notification
from .services.luck_service import (
    AttemptConflictError,
    AttemptWalletMismatchError,
    IdempotencyConflictError,
    InsufficientTicketsError,
    LuckEventCompletedError,
    LuckEventError,
    LuckEventExhaustedError,
    LuckEventNotActiveError,
    LuckEventNotFoundError,
    LuckEventService,
    LuckEventTimeWindowError,
    _ensure_utc,
)
from .services.ticket_service import TicketService
from .services.wallet_service import WalletService

UUIDV4_REGEX = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

# Process-local sliding window rate limiter: 5 fresh plays / 60 seconds per customer per event.
# GAP-04 KNOWN LIMITATION: This counter is in-memory and per-process. In multi-worker deployments
# (e.g. Railway with multiple replicas), each worker has its own counter so the effective
# limit is 5 × N plays per minute across N workers. The database-level attempt_id idempotency
# is the real financial-correctness guard; this limiter is a UX convenience only.
# A Redis-backed counter would be required for a strict cross-process limit.
luck_play_rate_limiter = RateLimiter(limit=5, window_seconds=60)


class LuckEventListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    status: str
    ticket_cost: int
    prize_amount: Decimal
    currency: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_playable: bool
    is_exhausted: bool


class LuckEventDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    status: str
    ticket_cost: int
    prize_amount: Decimal
    currency: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_playable: bool
    is_exhausted: bool
    created_at: datetime | None = None


class LuckPlayRequest(BaseModel):
    attempt_id: str = Field(..., description="Client-generated UUIDv4 attempt ID")


class LuckPlayResponse(BaseModel):
    ok: bool = True
    is_win: bool
    attempt_id: str
    event_id: int
    event_name: str
    tickets_burned: int
    prize_amount: Decimal | None = None
    currency: str
    message: str


class CustomerTicketBalanceResponse(BaseModel):
    available_tickets: int
    total_earned: int
    total_spent: int


class CustomerTicketItemResponse(BaseModel):
    sequence: int
    delta: int
    balance_after: int
    source_type: str
    description: str | None = None
    created_at: datetime


class CustomerTicketHistoryResponse(BaseModel):
    items: list[CustomerTicketItemResponse]
    total: int
    limit: int
    offset: int


class CustomerWalletResponse(BaseModel):
    currency: str
    balance: Decimal
    total_earned: Decimal
    total_spent: Decimal = Decimal("0.00")
    locked_balance: Decimal = Decimal("0.00")
    deposit_cooldown_remaining_seconds: int = 0


class CustomerWalletHistoryItem(BaseModel):
    id: int
    type: str
    label: str
    amount: Decimal
    currency: str
    created_at: datetime
    description: str | None = None
    balance_after: Decimal | None = None
    label_ar: str | None = None


class CustomerWalletHistoryResponse(BaseModel):
    items: list[CustomerWalletHistoryItem]
    total: int
    page: int
    page_size: int
    total_pages: int



def _compute_is_playable(event: LuckEvent) -> bool:
    """Read-side derivation of is_playable using UTC half-open interval [starts_at, ends_at).

    Intentional compatibility condition: Phase 4 read-side uses strict half-open:
        now >= starts_at AND now < ends_at
    At now == ends_at, is_playable is False.
    (Authoritative Phase 3 play() accepts now == ends_at, which is preserved untouched).
    """
    now_utc = datetime.now(UTC)
    starts_at_utc = _ensure_utc(event.starts_at)
    ends_at_utc = _ensure_utc(event.ends_at)
    return (
        event.status == "ACTIVE"
        and (starts_at_utc is None or now_utc >= starts_at_utc)
        and (ends_at_utc is None or now_utc < ends_at_utc)
    )


def _build_play_response(attempt: LuckEventAttempt, event_name: str) -> LuckPlayResponse:
    if attempt.is_win:
        msg = (
            f"🎉 تهانينا! لقد فزت بـ {attempt.prize_credited} {attempt.currency}!\n"
            f"Congratulations! You won {attempt.prize_credited} {attempt.currency}!"
        )
        prize_amt = attempt.prize_credited
    else:
        msg = (
            f"حظاً أوفر في المرة القادمة! تم استخدام {attempt.tickets_burned} تذاكر.\n"
            f"Better luck next time! {attempt.tickets_burned} tickets used."
        )
        prize_amt = None

    return LuckPlayResponse(
        ok=True,
        is_win=attempt.is_win,
        attempt_id=attempt.attempt_id,
        event_id=attempt.event_id,
        event_name=event_name,
        tickets_burned=attempt.tickets_burned,
        prize_amount=prize_amt,
        currency=attempt.currency,
        message=msg,
    )


@router.get("/luck-events", response_model=list[LuckEventListItem])
def list_luck_events(
    customer: User | None = Depends(get_optional_customer),
    db: Session = Depends(get_db),
) -> list[LuckEventListItem]:
    """List customer-visible luck events (ACTIVE, EXHAUSTED, COMPLETED).

    Strict EGP contract: Only events with currency == 'EGP' are returned.
    Non-EGP events are excluded from discovery.
    """
    stmt = (
        select(LuckEvent)
        .where(
            LuckEvent.status.in_(["ACTIVE", "EXHAUSTED", "COMPLETED"]),
            LuckEvent.currency == "EGP",
        )
        .order_by(
            case((LuckEvent.status == "ACTIVE", 1), else_=2),
            LuckEvent.created_at.desc(),
        )
        .limit(20)
    )
    events = list(db.scalars(stmt))
    return [
        LuckEventListItem(
            id=e.id,
            name=e.name,
            description=e.description,
            status=e.status,
            ticket_cost=e.ticket_cost,
            prize_amount=e.prize_amount,
            currency=e.currency,
            starts_at=e.starts_at,
            ends_at=e.ends_at,
            is_playable=_compute_is_playable(e),
            is_exhausted=(e.status == "EXHAUSTED"),
        )
        for e in events
    ]


@router.get("/luck-events/{event_id}", response_model=LuckEventDetail)
def get_luck_event_detail(
    event_id: int,
    customer: User | None = Depends(get_optional_customer),
    db: Session = Depends(get_db),
) -> LuckEventDetail:
    """Retrieve details for a customer-visible luck event.

    Returns 404 if event does not exist, status is not customer-visible, or currency != 'EGP'.
    """
    event = db.get(LuckEvent, event_id)
    if not event or event.currency != "EGP" or event.status not in ("ACTIVE", "EXHAUSTED", "COMPLETED"):
        raise HTTPException(
            status_code=404,
            detail="Event not found.",
            headers={"X-Error-Code": "EVENT_NOT_FOUND"},
        )
    return LuckEventDetail(
        id=event.id,
        name=event.name,
        description=event.description,
        status=event.status,
        ticket_cost=event.ticket_cost,
        prize_amount=event.prize_amount,
        currency=event.currency,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        is_playable=_compute_is_playable(event),
        is_exhausted=(event.status == "EXHAUSTED"),
        created_at=event.created_at,
    )


@router.post("/luck-events/{event_id}/play", response_model=LuckPlayResponse)
def play_luck_event(
    event_id: int,
    body: LuckPlayRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LuckPlayResponse:
    """Execute a play attempt on a luck event with idempotency, EGP contract, and rate limiting."""
    # 1. Format validation (no DB call, no rate limit slot consumed)
    if not UUIDV4_REGEX.match(body.attempt_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid attempt ID format.",
            headers={"X-Error-Code": "INVALID_ATTEMPT_ID"},
        )

    # 2. Strict EGP contract & event existence pre-check (un-locked SELECT)
    event_meta = db.get(LuckEvent, event_id)
    if not event_meta:
        raise HTTPException(
            status_code=404,
            detail="Event not found.",
            headers={"X-Error-Code": "EVENT_NOT_FOUND"},
        )
    if event_meta.currency != "EGP":
        raise HTTPException(
            status_code=400,
            detail="Only EGP luck events are supported.",
            headers={"X-Error-Code": "UNSUPPORTED_CURRENCY"},
        )

    # 3. Idempotent pre-query (lightweight SELECT on indexed attempt_id)
    existing = db.scalar(
        select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == body.attempt_id)
    )
    if existing is not None:
        if existing.customer_id != customer.id or existing.event_id != event_id:
            raise HTTPException(
                status_code=409,
                detail="This attempt ID is not valid for this event or customer.",
                headers={"X-Error-Code": "ATTEMPT_CONFLICT"},
            )
        event_name = event_meta.name if event_meta else "Luck Event"
        return _build_play_response(existing, event_name)

    # 4. Rate limit check (applied only to fresh attempts)
    play_key = f"luck_play:{customer.id}:{event_id}"
    if not luck_play_rate_limiter.allow(play_key):
        raise HTTPException(
            status_code=429,
            detail="Play rate limit exceeded. Please wait a moment.",
            headers={"X-Error-Code": "RATE_LIMITED"},
        )

    # 5. Authoritative execution via LuckEventService
    luck_svc = LuckEventService(db)
    try:
        attempt = luck_svc.play(customer.id, event_id, body.attempt_id)
    except LuckEventNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Event not found.",
            headers={"X-Error-Code": "EVENT_NOT_FOUND"},
        )
    except LuckEventTimeWindowError:
        raise HTTPException(
            status_code=400,
            detail="This event has not started yet.",
            headers={"X-Error-Code": "EVENT_NOT_STARTED"},
        )
    except LuckEventCompletedError:
        raise HTTPException(
            status_code=400,
            detail="This event has ended.",
            headers={"X-Error-Code": "EVENT_COMPLETED"},
        )
    except LuckEventExhaustedError:
        raise HTTPException(
            status_code=400,
            detail="All prizes have been distributed.",
            headers={"X-Error-Code": "EVENT_EXHAUSTED"},
        )
    except LuckEventNotActiveError:
        raise HTTPException(
            status_code=400,
            detail="This event is not currently active.",
            headers={"X-Error-Code": "EVENT_NOT_ACTIVE"},
        )
    except InsufficientTicketsError:
        raise HTTPException(
            status_code=400,
            detail="You don't have enough tickets to play.",
            headers={"X-Error-Code": "INSUFFICIENT_TICKETS"},
        )
    except (AttemptConflictError, AttemptWalletMismatchError, IdempotencyConflictError):
        raise HTTPException(
            status_code=409,
            detail="This attempt ID is not valid for this event or customer.",
            headers={"X-Error-Code": "ATTEMPT_CONFLICT"},
        )
    except Exception:
        logger.exception(
            "luck_play_unexpected_error: attempt_id=%s event_id=%s customer_id=%s",
            body.attempt_id,
            event_id,
            customer.id,
        )
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred. Please retry.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )

    # 6. Enqueue outcome notification in savepoint inside caller transaction
    if attempt.is_win:
        enqueue_luck_win_notification(db, attempt, customer, settings)
    else:
        enqueue_luck_loss_notification(db, attempt, customer, settings)

    # 7. Enqueue per-attempt admin notification (SAVEPOINT-isolated, failure does not abort commit)
    try:
        from .services.luck_notifications import enqueue_luck_attempt_notification
        enqueue_luck_attempt_notification(db, attempt, customer, settings)
    except Exception:
        logger.warning(
            "luck_attempt_notification_enqueue_failed: attempt_id=%s",
            attempt.attempt_id,
        )

    # 8. Single atomic commit
    db.commit()
    return _build_play_response(attempt, event_meta.name)


class LuckAttemptHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    attempt_id: str
    event_id: int
    event_name: str | None = None
    is_win: bool
    tickets_burned: int
    prize_credited: Decimal
    currency: str
    created_at: datetime


class LuckAttemptHistoryResponse(BaseModel):
    items: list[LuckAttemptHistoryItem]
    total: int
    page: int
    page_size: int
    total_pages: int


@router.get("/me/luck-events/attempts", response_model=LuckAttemptHistoryResponse)
def get_customer_luck_attempt_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> LuckAttemptHistoryResponse:
    """Paginated luck event play history for the authenticated customer.

    Returns all attempts (wins and losses) newest first.
    """
    base_q = (
        select(LuckEventAttempt)
        .where(LuckEventAttempt.customer_id == customer.id)
    )
    total = db.scalar(select(func.count()).select_from(base_q.subquery())) or 0
    offset = (page - 1) * page_size
    attempts = list(
        db.scalars(
            base_q.order_by(LuckEventAttempt.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
    )

    items = []
    for a in attempts:
        event_name: str | None = None
        if a.event_id:
            evt = db.get(LuckEvent, a.event_id)
            event_name = evt.name if evt else None
        items.append(
            LuckAttemptHistoryItem(
                attempt_id=a.attempt_id,
                event_id=a.event_id,
                event_name=event_name,
                is_win=a.is_win,
                tickets_burned=a.tickets_burned,
                prize_credited=a.prize_credited,
                currency=a.currency,
                created_at=a.created_at,
            )
        )

    total_pages = max(1, (total + page_size - 1) // page_size)
    return LuckAttemptHistoryResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/me/tickets", response_model=CustomerTicketBalanceResponse)
def get_customer_ticket_balance(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerTicketBalanceResponse:
    """Retrieve ticket balance for authenticated customer."""
    svc = TicketService(db)
    balance = svc.get_or_create_balance(customer.id)
    return CustomerTicketBalanceResponse(
        available_tickets=balance.available_tickets,
        total_earned=balance.total_earned_tickets,
        total_spent=balance.total_spent_tickets,
    )


@router.get("/tickets/history", response_model=CustomerTicketHistoryResponse)
@router.get("/me/tickets/history", response_model=CustomerTicketHistoryResponse)
def get_customer_ticket_history(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerTicketHistoryResponse:
    """Retrieve paginated ticket transaction history for authenticated customer."""
    total = db.scalar(
        select(func.count(CustomerTicket.id)).where(CustomerTicket.customer_id == customer.id)
    ) or 0

    tickets = list(
        db.scalars(
            select(CustomerTicket)
            .where(CustomerTicket.customer_id == customer.id)
            .order_by(CustomerTicket.ticket_sequence.desc())
            .offset(offset)
            .limit(limit)
        )
    )

    items = [
        CustomerTicketItemResponse(
            sequence=t.ticket_sequence,
            delta=t.delta,
            balance_after=t.balance_after,
            source_type=t.source_type,
            description=t.description,
            created_at=t.created_at,
        )
        for t in tickets
    ]

    return CustomerTicketHistoryResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/me/wallet", response_model=CustomerWalletResponse)
def get_customer_wallet(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWalletResponse:
    """Retrieve EGP wallet balance for authenticated customer."""
    svc = WalletService(db)
    wallet = svc.get_or_create_wallet(customer.id, "EGP")
    dep_svc = DepositService(db)
    cooldown_remaining = dep_svc.get_deposit_cooldown_remaining_seconds(customer.id)
    return CustomerWalletResponse(
        currency=wallet.currency,
        balance=wallet.balance,
        total_earned=wallet.total_earned,
        total_spent=wallet.total_spent,
        locked_balance=wallet.locked_balance,
        deposit_cooldown_remaining_seconds=cooldown_remaining,
    )


CUSTOMER_TRANSACTION_LABELS: dict[str, str] = {
    "LUCK_EVENT_WIN": "مكافأة مسابقة الحظ",
    "STORE_PURCHASE": "شراء من متجر ساب زون",
    "ORDER_REFUND": "استرداد قيمة طلب",
    "WITHDRAWAL_LOCK": "طلب سحب رصيد - قيد المعالجة",
    "WITHDRAWAL_UNLOCK": "استعادة رصيد سحب ملغي",
    "WITHDRAWAL_PAID": "اكتمال تحويل الرصيد",
    "ADMIN_CREDIT": "إيداع تسوية إدارية",
    "ADMIN_DEBIT": "خصم تسوية إدارية",
    "WALLET_DEPOSIT": "شحن المحفظة عبر بوابة الدفع",
}


@router.get("/me/wallet/history", response_model=CustomerWalletHistoryResponse)
def get_customer_wallet_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWalletHistoryResponse:
    """Retrieve customer's wallet transaction history (EGP only).

    Strict customer isolation, pagination, newest first (wallet_sequence DESC).
    Masks internal sequences, admin IDs, and raw ledger internals.
    """
    svc = WalletService(db)
    wallet = svc.get_or_create_wallet(customer.id, "EGP")

    q = select(WalletTransaction).where(
        WalletTransaction.wallet_id == wallet.id,
        WalletTransaction.customer_id == customer.id,
        WalletTransaction.currency == "EGP",
    )

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size)) if total > 0 else 1
    offset = (page - 1) * page_size

    tx_rows = list(
        db.scalars(
            q.order_by(WalletTransaction.wallet_sequence.desc())
            .offset(offset)
            .limit(page_size)
        )
    )

    items: list[CustomerWalletHistoryItem] = []
    for tx in tx_rows:
        label = CUSTOMER_TRANSACTION_LABELS.get(tx.type, tx.type)
        if tx.type == "WITHDRAWAL_PAID":
            amt = -abs(tx.locked_delta)
        elif tx.type in {"STORE_PURCHASE", "ADMIN_DEBIT", "WITHDRAWAL_LOCK"}:
            amt = -abs(tx.available_delta)
        else:
            amt = abs(tx.available_delta)

        items.append(
            CustomerWalletHistoryItem(
                id=tx.id,
                type=tx.type,
                label=label,
                amount=amt,
                currency=tx.currency,
                created_at=tx.created_at,
                description=tx.description,
                balance_after=tx.balance_after,
                label_ar=CUSTOMER_TRANSACTION_LABELS.get(tx.type, label),
            )
        )

    return CustomerWalletHistoryResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# ---------------------------------------------------------------------------
# Wallet Economy v2.7 — Phase 7B: Customer EGP Wallet Withdrawals
# ---------------------------------------------------------------------------


class CustomerWithdrawalCreateRequest(BaseModel):
    amount: Decimal = Field(..., description="Withdrawal amount in EGP (50.00 to 5,000.00)")
    destination_type: str = Field(..., description="vodafone_cash, instapay, or bank_account")
    destination_account: str = Field(..., description="Target mobile number, handle, or IBAN")
    beneficiary_name: str | None = Field(default=None, description="Input-only beneficiary name for bank accounts")
    idempotency_key: str = Field(..., description="Client-generated unique idempotency key")


class CustomerWithdrawalItem(BaseModel):
    id: int
    internal_withdrawal_id: str
    amount: Decimal
    currency: str
    status: str
    destination_type: str
    destination_account: str  # Always masked in customer payloads
    created_at: datetime
    updated_at: datetime
    terminal_at: datetime | None = None


class CustomerWithdrawalsResponse(BaseModel):
    items: list[CustomerWithdrawalItem]
    total: int
    page: int
    page_size: int
    total_pages: int


@router.post("/me/withdrawals", status_code=status.HTTP_201_CREATED, response_model=CustomerWithdrawalItem)
def create_customer_withdrawal(
    payload: CustomerWithdrawalCreateRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWithdrawalItem:
    """Submit a customer withdrawal request. Caller transaction owns single commit."""
    service = WithdrawalService(db)
    try:
        withdrawal = service.request_withdrawal(
            customer_id=customer.id,
            amount=payload.amount,
            destination_type=payload.destination_type,
            destination_account=payload.destination_account,
            client_idempotency_key=payload.idempotency_key,
            beneficiary_name=payload.beneficiary_name,
        )
        db.commit()
        db.refresh(withdrawal)
        return CustomerWithdrawalItem(
            id=withdrawal.id,
            internal_withdrawal_id=withdrawal.internal_withdrawal_id,
            amount=withdrawal.amount,
            currency=withdrawal.currency,
            status=withdrawal.status,
            destination_type=withdrawal.destination_type,
            destination_account=withdrawal.masked_destination_account,
            created_at=withdrawal.created_at,
            updated_at=withdrawal.updated_at,
            terminal_at=withdrawal.terminal_at,
        )
    except (
        ActiveWithdrawalExistsError,
        DailyLimitExceededError,
        CooldownActiveError,
        InvalidAmountError,
        InvalidCurrencyError,
        InvalidDestinationError,
        InsufficientFundsError,
    ) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except (IdempotencyConflictError, WithdrawalIdempotencyConflictError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.get("/me/withdrawals", response_model=CustomerWithdrawalsResponse)
def list_customer_withdrawals(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    status_filter: str | None = Query(default=None, alias="status"),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWithdrawalsResponse:
    """Retrieve customer's withdrawal history (masked destination accounts)."""
    q = select(WithdrawalRequest).where(WithdrawalRequest.customer_id == customer.id)
    if status_filter:
        q = q.where(WithdrawalRequest.status == status_filter.strip().upper())

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size)) if total > 0 else 1
    offset = (page - 1) * page_size

    rows = list(
        db.scalars(
            q.order_by(WithdrawalRequest.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
    )

    items = [
        CustomerWithdrawalItem(
            id=w.id,
            internal_withdrawal_id=w.internal_withdrawal_id,
            amount=w.amount,
            currency=w.currency,
            status=w.status,
            destination_type=w.destination_type,
            destination_account=w.masked_destination_account,
            created_at=w.created_at,
            updated_at=w.updated_at,
            terminal_at=w.terminal_at,
        )
        for w in rows
    ]

    return CustomerWithdrawalsResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/me/withdrawals/{id}", response_model=CustomerWithdrawalItem)
def get_customer_withdrawal_detail(
    id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWithdrawalItem:
    """Retrieve detail of a specific customer withdrawal (masked destination account)."""
    withdrawal = db.execute(
        select(WithdrawalRequest).where(
            WithdrawalRequest.id == id,
            WithdrawalRequest.customer_id == customer.id,
        )
    ).scalar_one_or_none()
    if not withdrawal:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Withdrawal #{id} not found.")

    return CustomerWithdrawalItem(
        id=withdrawal.id,
        internal_withdrawal_id=withdrawal.internal_withdrawal_id,
        amount=withdrawal.amount,
        currency=withdrawal.currency,
        status=withdrawal.status,
        destination_type=withdrawal.destination_type,
        destination_account=withdrawal.masked_destination_account,
        created_at=withdrawal.created_at,
        updated_at=withdrawal.updated_at,
        terminal_at=withdrawal.terminal_at,
    )


@router.post("/me/withdrawals/{id}/cancel", response_model=CustomerWithdrawalItem)
def cancel_customer_withdrawal(
    id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWithdrawalItem:
    """Cancel a customer's own REQUESTED withdrawal and release locked balance."""
    service = WithdrawalService(db)
    try:
        withdrawal = service.cancel_withdrawal(customer_id=customer.id, withdrawal_id=id)
        db.commit()
        db.refresh(withdrawal)
        return CustomerWithdrawalItem(
            id=withdrawal.id,
            internal_withdrawal_id=withdrawal.internal_withdrawal_id,
            amount=withdrawal.amount,
            currency=withdrawal.currency,
            status=withdrawal.status,
            destination_type=withdrawal.destination_type,
            destination_account=withdrawal.masked_destination_account,
            created_at=withdrawal.created_at,
            updated_at=withdrawal.updated_at,
            terminal_at=withdrawal.terminal_at,
        )
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


# ---------------------------------------------------------------------------
# Wallet Deposit via Payment Gateway (Sha7nawy)
# ---------------------------------------------------------------------------


class CustomerDepositCreateRequest(BaseModel):
    amount: Decimal = Field(..., description="Deposit amount in EGP (5.00 to 10,000.00)")
    wallet_method: str = Field(..., pattern=r"^(vf_cash|or_cash|et_cash|cryptobot)$", description="vf_cash, or_cash, et_cash, or cryptobot")
    wallet_number: str | None = Field(default=None, description="11-digit Egyptian mobile wallet number (for telecom cash)")
    idempotency_key: str = Field(..., min_length=8, max_length=64, description="Client-generated unique idempotency key")


class CustomerDepositItem(BaseModel):
    id: int
    internal_deposit_id: str
    amount: Decimal
    currency: str
    status: str
    wallet_method: str
    wallet_number_last4: str | None = None
    deposit_amount_crypto: Decimal | None = None
    crypto_asset: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    pay_url: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    instruction: str | None = None
    cooldown_remaining_seconds: int = 0


class CustomerDepositsResponse(BaseModel):
    items: list[CustomerDepositItem]
    total: int
    page: int
    page_size: int
    total_pages: int


def _deposit_to_item(
    deposit: WalletDeposit,
    message: str | None = None,
    cooldown_remaining_seconds: int | None = None,
) -> CustomerDepositItem:
    wallet_names_ar = {
        "vf_cash": "فودافون كاش",
        "or_cash": "أورنج كاش",
        "et_cash": "اتصالات كاش",
        "cryptobot": "CryptoBot (USDT)",
    }
    wallet_names_en = {
        "vf_cash": "Vodafone Cash",
        "or_cash": "Orange Cash",
        "et_cash": "Etisalat Cash",
        "cryptobot": "CryptoBot (USDT)",
    }
    user_lang = "ar"
    if deposit.customer and getattr(deposit.customer, "language_code", None):
        user_lang = resolve_lang(deposit.customer.language_code)

    w_dict = wallet_names_ar if user_lang == "ar" else wallet_names_en
    w_label = w_dict.get(deposit.wallet_method, deposit.wallet_method)

    if deposit.wallet_method == "cryptobot":
        crypto_amt = deposit.deposit_amount_crypto or Decimal("0.00")
        crypto_cur = deposit.crypto_asset or "USDT"
        if user_lang == "ar":
            instruction = (
                f"💎 يرجى فتح رابط الدفع عبر CryptoBot لتحويل {crypto_amt:.2f} {crypto_cur} لتأكيد شحن محفظتك بقيمة {deposit.amount:.2f} {deposit.currency}."
                if deposit.status == "PENDING"
                else (message or None)
            )
        else:
            instruction = (
                f"💎 Please open the CryptoBot link to transfer {crypto_amt:.2f} {crypto_cur} to credit your wallet with {deposit.amount:.2f} {deposit.currency}."
                if deposit.status == "PENDING"
                else (message or None)
            )
    else:
        if user_lang == "ar":
            instruction = (
                f"📱 يرجى فتح هاتفك وتأكيد طلب الدفع بقيمة {deposit.amount:.2f} {deposit.currency} عبر محفظة {w_label}."
                if deposit.status == "PENDING"
                else (message or None)
            )
        else:
            instruction = (
                f"📱 Please open your phone and confirm the payment request of {deposit.amount:.2f} {deposit.currency} via {w_label}."
                if deposit.status == "PENDING"
                else (message or None)
            )

    rem_cd = 0
    if cooldown_remaining_seconds is not None:
        rem_cd = cooldown_remaining_seconds
    elif deposit.created_at:
        dep_created = deposit.created_at
        if dep_created.tzinfo is None:
            dep_created = dep_created.replace(tzinfo=UTC)
        elapsed = (datetime.now(UTC) - dep_created).total_seconds()
        if elapsed < 120:
            rem_cd = max(1, int(math.ceil(120 - elapsed)))

    pay_link = message if (message and message.startswith("http")) else None
    if not pay_link and deposit.wallet_method == "cryptobot" and deposit.raw_response:
        pay_link = deposit.raw_response.get("bot_invoice_url") or deposit.raw_response.get("pay_url")

    return CustomerDepositItem(
        id=deposit.id,
        internal_deposit_id=deposit.internal_deposit_id,
        amount=deposit.amount,
        currency=deposit.currency,
        status=deposit.status,
        wallet_method=deposit.wallet_method,
        wallet_number_last4=deposit.wallet_number_last4,
        deposit_amount_crypto=deposit.deposit_amount_crypto,
        crypto_asset=deposit.crypto_asset,
        exchange_rate_snapshot=deposit.exchange_rate_snapshot,
        pay_url=pay_link,
        created_at=deposit.created_at,
        updated_at=deposit.updated_at,
        completed_at=deposit.completed_at,
        instruction=instruction,
        cooldown_remaining_seconds=rem_cd,
    )


@router.post("/me/wallet/deposits", status_code=status.HTTP_201_CREATED, response_model=CustomerDepositItem)
def create_customer_deposit(
    payload: CustomerDepositCreateRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CustomerDepositItem:
    """Initiate a wallet deposit via payment gateway."""

    if payload.wallet_method == "cryptobot":
        if not PaymentMethodsSettingsService(db).is_enabled("cryptobot", settings):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CryptoBot deposits are currently disabled.",
            )
        from .providers.cryptobot import CryptoBotProvider
        provider: Any = CryptoBotProvider(settings)
    else:
        from .providers.payment_gateway import Sha7nawyPaymentProvider
        provider = Sha7nawyPaymentProvider(settings)

    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient
        sender = TelegramClient(settings)
    notifications = NotificationService(db, sender)

    service = DepositService(db, settings, notifications)
    try:
        deposit, message = service.create_deposit_request(
            customer_id=customer.id,
            amount=payload.amount,
            wallet_method=payload.wallet_method,
            wallet_number=payload.wallet_number or "",
            client_idempotency_key=payload.idempotency_key,
            provider=provider,
        )
        return _deposit_to_item(deposit, message, cooldown_remaining_seconds=120)
    except DepositCooldownError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "message": exc.message,
                "code": "DEPOSIT_COOLDOWN_ACTIVE",
                "retry_after_seconds": exc.retry_after_seconds,
            },
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    except (InvalidDepositAmountError, InvalidDepositMethodError, InvalidDepositPhoneError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except DepositConcurrentError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DepositIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DepositStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DepositNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ProviderNotConfigured as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except ProviderError as exc:
        logger.warning(
            "create_customer_deposit_gateway_rejected: "
            "status_code=%s code=%s message=%s",
            getattr(exc, "status_code", None),
            getattr(exc, "code", None),
            getattr(exc, "supplier_message", None) or str(exc),
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except DepositError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        logger.exception("create_customer_deposit_failed: %s", exc)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to initiate deposit")


@router.get("/me/wallet/deposits", response_model=CustomerDepositsResponse)
def list_customer_deposits(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    status_filter: str | None = Query(default=None, alias="status"),
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerDepositsResponse:
    """Paginated listing of customer's deposits with customer isolation."""
    service = DepositService(db)
    deposits, total = service.list_deposits(
        customer_id=customer.id,
        page=page,
        page_size=page_size,
        status_filter=status_filter,
    )
    total_pages = max(1, -(-total // page_size)) if total > 0 else 1
    return CustomerDepositsResponse(
        items=[_deposit_to_item(d) for d in deposits],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/me/wallet/deposits/{id}", response_model=CustomerDepositItem)
def get_customer_deposit_detail(
    id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerDepositItem:
    """Retrieve specific deposit details with customer isolation."""
    service = DepositService(db)
    try:
        deposit = service.get_deposit(deposit_id=id, customer_id=customer.id)
        return _deposit_to_item(deposit)
    except DepositNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post("/me/wallet/deposits/{id}/cancel", response_model=CustomerDepositItem)
def cancel_customer_deposit_endpoint(
    id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerDepositItem:
    """Cancel a pending deposit."""
    service = DepositService(db)
    try:
        deposit = service.cancel_deposit(deposit_id=id, customer_id=customer.id)
        return _deposit_to_item(deposit)
    except DepositNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except DepositStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/me/wallet/deposits/{id}/refresh", response_model=CustomerDepositItem)
def refresh_customer_deposit_endpoint(
    id: int,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerDepositItem:
    """Reconcile pending deposit status against payment gateway."""
    settings = get_settings()
    from .providers.payment_gateway import Sha7nawyPaymentProvider
    provider = Sha7nawyPaymentProvider(settings)

    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient
        sender = TelegramClient(settings)
    notifications = NotificationService(db, sender)

    service = DepositService(db, settings, notifications)
    try:
        deposit, message = service.refresh_deposit_status(
            deposit_id=id,
            customer_id=customer.id,
            provider=provider,
        )
        return _deposit_to_item(deposit, message)
    except DepositNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except DepositStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ProviderNotConfigured as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except DepositError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        logger.exception("refresh_customer_deposit_failed")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to refresh deposit")


