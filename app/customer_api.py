"""app/customer_api.py

Customer-facing Telegram Mini App API routes.
Provides catalog browsing, live price resolution, promo code validation,
secure checkout with Egyptian mobile wallets, order status tracking,
fulfillment delivery results, and customer referral statistics.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .models import (
    Category,
    Giveaway,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Payment,
    Product,
    PromoCode,
    ReferralChance,
    User,
)
from .pricing import money
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .services.capacity import SupplierCapacityService
from .services.catalog import CatalogService, resolve_final_price
from .services.customer_auth import (
    create_customer_session_token,
    get_current_customer,
    get_optional_customer,
    get_token_secret,
    validate_telegram_init_data,
)
from .services.giveaway_service import AttemptResultType, GiveawayService
from .services.orders import CheckoutError, OrderService
from .services.promocode_service import PromoCodeService
from .services.referral_service import ReferralService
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
    category_id: int | None = None
    category_name: str | None = None
    duration: str | None = None
    delivery_type: str | None = None
    image_url: str | None = None
    in_stock: bool = True
    available_quantity: int = 99
    platform_key: str | None = None
    custom_emoji_id: str | None = None
    is_team_invite: bool = False
    is_featured: bool = False


class MarketProductDetailResponse(MarketProductItemResponse):
    instructions: str | None = None
    required_inputs: list[dict[str, Any]] = []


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
    wallet_method: str = Field(..., pattern=r"^(vf_cash|or_cash|et_cash)$")
    wallet_number: str = Field(..., pattern=r"^\d{11}$")
    promocode: str | None = None
    collected_inputs: dict[str, Any] = Field(default_factory=dict)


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


class MarketConfigResponse(BaseModel):
    app_name: str
    app_version: str
    currency: str = "EGP"
    bot_username: str
    support_username: str
    support_url: str = ""
    miniapp_url: str
    wallets: list[dict[str, str]]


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
    available_chances: int = 0


class MarketGiveawayDetailResponse(MarketGiveawaySummary):
    claimed_ticket_numbers: list[int] = []


class GiveawayPickRequest(BaseModel):
    ticket_number: int = Field(..., ge=1, le=100)


class GiveawayPickResponse(BaseModel):
    type: str  # WIN, LOSS, COOLDOWN_ACTIVE, ALREADY_CLAIMED, ALREADY_WON, EXPIRED_OR_ENDED
    message: str
    ticket_number: int
    remaining_cooldown_seconds: int = 0
    remaining_chances: int = 0
    prize_name: str | None = None
    winner_order_id: int | None = None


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
        token=token,
    )


@router.get("/config", response_model=MarketConfigResponse)
def get_market_config(settings: Settings = Depends(get_settings)) -> MarketConfigResponse:
    """Public marketplace configuration and available mobile wallet methods."""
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
    support_handle = (settings.support_username or "").strip().lstrip("@")
    support_url = f"https://t.me/{support_handle}" if support_handle else ""
    return MarketConfigResponse(
        app_name=settings.app_name,
        app_version=settings.app_version,
        currency="EGP",
        bot_username=settings.telegram_bot_token.split(":")[0] if settings.telegram_bot_token else "SubZoneBot",
        support_username=support_handle,
        support_url=support_url,
        miniapp_url=settings.get_effective_miniapp_url(),
        wallets=wallets,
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
            Product.availability.is_(True),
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
    capacity_svc = SupplierCapacityService(db, settings)

    query = (
        select(Product)
        .where(
            Product.is_active.is_(True),
            Product.availability.is_(True),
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

    # Pre-fetch capacity snapshot
    capacities = capacity_svc.get_category_capacities(products) if products else {}

    results = []
    for p in products:
        cap = capacities.get(p.id)
        in_stock = cap.is_purchasable if cap else p.availability
        avail_qty = cap.available_quantity if cap else 10
        effective_price = resolve_final_price(p)

        meta = p.product_metadata or {}
        supplier_raw = meta.get("supplier_raw") or {}
        if meta.get("stock_override") is not None:
            try:
                avail_qty = int(meta["stock_override"])
                in_stock = avail_qty > 0
            except (ValueError, TypeError):
                pass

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
                category_id=p.category_id,
                category_name=p.category.name if p.category else None,
                duration=p.duration,
                delivery_type=p.delivery_type,
                image_url=image_url,
                in_stock=in_stock,
                available_quantity=avail_qty,
                platform_key=platform_key,
                custom_emoji_id=custom_emoji_id,
                is_team_invite=is_team_invite,
                is_featured=p.is_featured,
            )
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

    capacity_svc = SupplierCapacityService(db, settings)
    cap = capacity_svc.get_product_capacity(product, live=False)
    in_stock = cap.is_purchasable if cap else product.availability
    avail_qty = cap.available_quantity if cap else 99
    effective_price = resolve_final_price(product)

    meta = product.product_metadata or {}
    supplier_raw = meta.get("supplier_raw") or {}
    if meta.get("stock_override") is not None:
        try:
            avail_qty = int(meta["stock_override"])
            in_stock = avail_qty > 0
        except (ValueError, TypeError):
            pass

    is_team_invite = (
        str(supplier_raw.get("reseller_product_type") or "").lower() == "team_invite"
        or str(product.delivery_type or "").lower() == "team_invite"
    )

    # Collect required inputs schema (e.g. Email for team invite)
    required_inputs: list[dict[str, Any]] = []
    if is_team_invite:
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

    return MarketProductDetailResponse(
        id=product.id,
        supplier_product_id=product.supplier_product_id,
        name=product.name,
        display_name=product.display_name,
        description=clean_telegram_markup(product.description),
        price=effective_price,
        currency=product.currency,
        category_id=product.category_id,
        category_name=product.category.name if product.category else None,
        duration=product.duration,
        delivery_type=product.delivery_type,
        image_url=product.broadcast_image_url or meta.get("image_url"),
        in_stock=in_stock,
        available_quantity=avail_qty,
        platform_key=normalize_platform_name(product.display_name),
        custom_emoji_id=get_product_custom_emoji_id(product.display_name),
        is_team_invite=is_team_invite,
        is_featured=product.is_featured,
        instructions=instructions,
        required_inputs=required_inputs,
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
    clean_phone = re.sub(r"\D", "", body.wallet_number)
    if len(clean_phone) != 11:
        raise HTTPException(status_code=400, detail="Wallet phone number must be exactly 11 digits")

    order_svc = OrderService(db, settings)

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

        # 5. Create Order from checkout session
        order = order_svc.create_order_from_checkout(session.id, clean_phone)

        # 6. Request payment from payment provider
        payment_provider = Sha7nawyPaymentProvider(settings)
        order, payment, message = order_svc.create_payment_request(order.id, clean_phone, payment_provider)

        wallet_names = {
            "vf_cash": "Vodafone Cash (فودافون كاش)",
            "or_cash": "Orange Cash (أورانج كاش)",
            "et_cash": "Etisalat Cash (اتصالات كاش)",
        }
        w_label = wallet_names.get(body.wallet_method, body.wallet_method)

        instructions = (
            f"يرجى فتح تطبيق المحفظة الخاص بك أو الموافقة على طلب الدفع بقيمة {payment.amount} {payment.currency}.\n"
            f"Please approve the payment request of {payment.amount} {payment.currency} on your {w_label} wallet."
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
    except CheckoutError as exc:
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
                wallet_method=o.payment.wallet_method if o.payment else None,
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

    payment_instructions = None
    if order.status in {
        OrderStatus.PENDING_PAYMENT.value,
        OrderStatus.PAYMENT_CREATED.value,
        OrderStatus.PAYMENT_PENDING.value,
    }:
        amount = order.payment.amount if order.payment else order.customer_amount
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
        wallet_method=order.payment.wallet_method if order.payment else None,
        wallet_number_last4=order.payment.wallet_number_last4 if order.payment else None,
        gateway_reference=order.payment.gateway_reference if order.payment else None,
        delivery_codes=delivery_codes,
        delivery_instructions=delivery_instructions,
        is_fulfilled=(order.status == OrderStatus.FULFILLED.value),
        payment_instructions=payment_instructions,
        failure_reason=order.failure_reason,
        created_at=order.created_at,
        payment_confirmed_at=order.payment_confirmed_at,
        fulfilled_at=order.fulfilled_at,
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

    bot_name = settings.telegram_bot_token.split(":")[0] if settings.telegram_bot_token else "SubZoneBot"
    ref_link = f"https://t.me/{bot_name}?start=ref_{customer.telegram_user_id}"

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
        rem_cooldown = 0
        avail_chances = 0

        if customer:
            participant = gw_svc.get_user_participation(gw.id, customer.id)
            if participant and participant.is_winner:
                is_winner = True
            rem_cooldown = gw_svc.get_remaining_cooldown(gw.id, customer.id)
            if rem_cooldown > 0:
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
                remaining_cooldown_seconds=rem_cooldown,
                available_chances=avail_chances,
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
    rem_cooldown = 0
    avail_chances = 0

    if customer:
        ref_svc = ReferralService(db, settings)
        participant = gw_svc.get_user_participation(gw.id, customer.id)
        if participant and participant.is_winner:
            is_winner = True
        rem_cooldown = gw_svc.get_remaining_cooldown(gw.id, customer.id)
        if rem_cooldown > 0:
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
        remaining_cooldown_seconds=rem_cooldown,
        available_chances=avail_chances,
        claimed_ticket_numbers=claimed_tickets,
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

    return GiveawayPickResponse(
        type=result.type.value,
        message=result.message,
        ticket_number=body.ticket_number,
        remaining_cooldown_seconds=result.remaining_cooldown_seconds,
        remaining_chances=rem_chances,
        prize_name=prize_name,
        winner_order_id=winner_order_id,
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
    return LuckyBoxesResponse(
        available_silver=dash["available_silver"],
        available_gold=dash["available_gold"],
        friends_joined=dash["friends_joined"],
        friends_purchased=dash["friends_purchased"],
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
