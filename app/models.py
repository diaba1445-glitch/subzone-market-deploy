from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
    text,
)
from sqlalchemy.orm import Mapped, ORMExecuteState, Session as _Session, mapped_column, relationship

from .db import Base
from .state_machine import (
    CampaignEntryStatus,
    CampaignRuleType,
    CampaignStatus,
    FundingMode,
    GiveawayStatus,
    PrizeType,
    ReservationStatus,
    WinnerClaimStatus,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


money = Numeric(12, 2, asdecimal=True)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(255))
    first_name: Mapped[str | None] = mapped_column(String(255))
    last_name: Mapped[str | None] = mapped_column(String(255))
    language_code: Mapped[str | None] = mapped_column(String(20))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    is_bot_blocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    new_user_welcome_seen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    orders: Mapped[list["Order"]] = relationship(back_populates="user")
    deposits: Mapped[list["WalletDeposit"]] = relationship(
        back_populates="customer",
        primaryjoin="User.id == foreign(WalletDeposit.customer_id)",
        order_by="WalletDeposit.created_at.desc()",
    )


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="category")


class Provider(Base):
    """Registry of active supplier/resource-bot providers.

    Each provider has an independent product catalog. Products from different
    providers are never merged, even when their external product IDs overlap.
    The provider identity is preserved through the full order and fulfillment
    lifecycle via Product.provider_id and SupplierOrder.provider_id.

    Slugs:
        "insightx"  — InsightX Store (legacy / Provider A)
        "reseller"  — Reseller API at cgpt-active.pro (Provider B)
        "prodseller" — ProdSeller (Provider C)

    BINANCE_JIT fields:
        binance_uid — the provider's Binance Pay UID (receiver of JIT payouts).
                      NULL means this provider has not been configured for JIT funding.
                      Only providers in BINANCE_JIT_SUPPORTED_SLUGS may use JIT funding.
                      Do NOT store this in .env — it is admin-configurable via the
                      admin dashboard and persisted in this table.
    """

    __tablename__ = "supplier_providers"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    # ---------------------------------------------------------------------------
    # BINANCE_JIT funding (Phase 1 — populated in admin UI, used in Phase 6)
    # ---------------------------------------------------------------------------
    # Binance Pay recipient UID for JIT provider funding payouts.
    # NULL  → provider is not configured for BINANCE_JIT funding.
    # Non-NULL → the Binance UID to which payouts will be sent when funding mode is
    #            BINANCE_JIT and this provider is involved in an order.
    # Security note: Binance UIDs are not credentials — they identify a wallet
    # destination. Do not treat this field as secret, but do not log it needlessly.
    binance_uid: Mapped[str | None] = mapped_column(String(50), nullable=True)

    products: Mapped[list["Product"]] = relationship(back_populates="provider")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        # Composite UNIQUE: each provider can have its own product with the same
        # external ID. Products from different providers are independent records.
        UniqueConstraint("provider_id", "supplier_product_id", name="uq_products_provider_supplier"),
        Index("ix_products_active_category", "is_active", "category_id"),
        Index("ix_products_display_order", "display_order", "id"),
        Index("ix_products_is_master", "is_master"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # provider_id links this product to its supplier/resource-bot provider.
    # Default 1 = InsightX (backward compatible with all existing products).
    # Do NOT deduplicate products across providers — each (provider_id, supplier_product_id)
    # pair is an independent, separately-purchasable product.
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_providers.id"),
        nullable=False,
        default=1,
        server_default="1",
    )
    supplier_product_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # custom_name: optional admin-defined presentation override.
    # NULL or whitespace-only → product uses canonical supplier `name`.
    # Non-NULL string         → product uses `custom_name` for customer presentation.
    custom_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    supplier_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    customer_price: Mapped[Decimal] = mapped_column(money, nullable=False)
    # suggested_price: the price the pricing engine calculated from supplier cost + markup.
    # Stored for admin display ("Suggested Price") — the catalog sync keeps this up to date.
    suggested_price: Mapped[Decimal | None] = mapped_column(money, nullable=True)
    # customer_price_override_egp: optional admin override.
    # NULL  → use suggested_price (calculated by pricing engine).
    # Non-NULL → use this value as the final customer price.
    # MUST still pass profitability validation. Cannot be set below MIN_PROFIT threshold.
    customer_price_override_egp: Mapped[Decimal | None] = mapped_column(money, nullable=True)
    # manual_usdt_price: optional admin override for CryptoBot checkout.
    # NULL     → dynamic calculation based on customer_price / effective_usd_to_egp_rate.
    # Non-NULL → fixed price in USDT charged at CryptoBot checkout.
    manual_usdt_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="EGP", nullable=False)
    availability: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # store_visible: admin-controlled visibility in customer store.
    # Independent from supplier availability.
    # TRUE  → product may appear in customer store (if active & available & profitable)
    # FALSE → product is hidden from customer store by admin decision
    store_visible: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    # display_order: admin-controlled display sequence for store catalog.
    # Deterministic sequence with gap intervals (10, 20, 30...).
    display_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    duration: Mapped[str | None] = mapped_column(String(120))
    delivery_type: Mapped[str | None] = mapped_column(String(120))
    # DIRECT uses automated checkout; SUPPORT_ASSISTED starts a tracked support request.
    purchase_mode: Mapped[str] = mapped_column(
        String(30), default="DIRECT", server_default="DIRECT", nullable=False
    )
    # Supplier fulfillment is the default; OWN_STOCK delivers staff-imported values.
    fulfillment_source: Mapped[str] = mapped_column(
        String(24), default="SUPPLIER", server_default="SUPPLIER", nullable=False
    )
    own_stock_delivery_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Manual availability gate used only when purchase_mode is SUPPORT_ASSISTED.
    support_purchase_status: Mapped[str] = mapped_column(
        String(24), default="AVAILABLE", server_default="AVAILABLE", nullable=False
    )
    product_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # is_master: whether this product represents an aggregated master card
    # grouping multiple supplier child products with waterfall routing.
    is_master: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    provider: Mapped["Provider"] = relationship(back_populates="products")
    category: Mapped[Category | None] = relationship(back_populates="products")
    routing_rules: Mapped[list["ProductRoutingRule"]] = relationship(
        "ProductRoutingRule",
        foreign_keys="ProductRoutingRule.master_product_id",
        back_populates="master_product",
        cascade="all, delete-orphan",
        order_by="ProductRoutingRule.priority.asc()",
    )
    parent_routing_rule: Mapped["ProductRoutingRule | None"] = relationship(
        "ProductRoutingRule",
        foreign_keys="ProductRoutingRule.child_product_id",
        back_populates="child_product",
        uselist=False,
    )

    @property
    def display_name(self) -> str:
        """Effective customer-facing presentation name.

        Returns `custom_name` if non-empty and non-whitespace, otherwise the canonical supplier `name`.
        """
        if self.custom_name and self.custom_name.strip():
            return self.custom_name
        return self.name

    @property
    def broadcast_image_url(self) -> str | None:
        """Fixed broadcast image URL stored in product_metadata, with automatic platform visual fallback."""
        meta = self.product_metadata or {}
        explicit = (
            meta.get("broadcast_image_url")
            or meta.get("image_url")
            or meta.get("banner_url")
            or meta.get("cover_image_url")
        )
        if explicit and isinstance(explicit, str) and explicit.strip():
            return explicit.strip()

        from .telegram_icons import get_platform_cover_image
        return get_platform_cover_image(self.display_name or self.name)

    @property
    def is_featured(self) -> bool:
        """Whether this product is featured in the Mini App Today's Pick slider."""
        meta = self.product_metadata or {}
        return bool(meta.get("is_featured") or meta.get("todays_pick"))

    @property
    def stock_override(self) -> int | None:
        """Manual stock override for Mini App display (None = automatic capacity)."""
        meta = self.product_metadata or {}
        val = meta.get("stock_override")
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass
        return None

    @property
    def original_price(self) -> Decimal | None:
        """Manual original/previous price for strikethrough comparison in customer store.

        Stored in product_metadata for zero-migration safety.
        Returns None if not configured or invalid.
        """
        meta = self.product_metadata or {}
        val = meta.get("original_price")
        if val is not None:
            try:
                dec = Decimal(str(val))
                if dec > Decimal("0"):
                    return dec
            except (ValueError, TypeError, ArithmeticError):
                pass
        return None


class ProductRoutingRule(Base):
    """Waterfall fulfillment routing rule linking a master card to a child supplier product.

    Invariants:
      - master_product_id cannot equal child_product_id (no self-reference).
      - child_product_id is unique: a supplier product can belong to at most one master group.
      - master_product_id + child_product_id is unique.
      - Priority defines deterministic failover order (1 = first choice, 2 = fallback...).
    """

    __tablename__ = "product_routing_rules"
    __table_args__ = (
        UniqueConstraint("child_product_id", name="uq_routing_child_single_master"),
        UniqueConstraint("master_product_id", "child_product_id", name="uq_routing_master_child"),
        CheckConstraint("master_product_id != child_product_id", name="ck_routing_no_self_reference"),
        Index("ix_routing_master_priority", "master_product_id", "priority"),
        Index("ix_routing_child_product", "child_product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    master_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    child_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    master_product: Mapped["Product"] = relationship("Product", foreign_keys=[master_product_id], back_populates="routing_rules")
    child_product: Mapped["Product"] = relationship("Product", foreign_keys=[child_product_id], back_populates="parent_routing_rule")





class ResourceProduct(Base):
    """Source product data synchronized from resource/supplier bots.

    Represents what the resource bot reports. This data is kept strictly
    isolated from the customer-facing official Product catalog. Changes
    detected during synchronization are staged into CatalogChange rows
    for admin review and approval.
    """

    __tablename__ = "resource_products"
    __table_args__ = (
        UniqueConstraint("provider_id", "supplier_product_id", name="uq_resource_products_provider_supplier"),
        Index("ix_resource_products_provider", "provider_id"),
        Index("ix_resource_products_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("supplier_providers.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(String(255), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supplier_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    supplier_cost_usdt: Mapped[Decimal | None] = mapped_column(money, nullable=True)
    currency: Mapped[str] = mapped_column(String(20), default="EGP", nullable=False)
    raw_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    availability: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    duration: Mapped[str | None] = mapped_column(String(120), nullable=True)
    delivery_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    raw_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    provider: Mapped["Provider"] = relationship()
    product: Mapped["Product | None"] = relationship()


class CatalogChange(Base):
    """Pending or reviewed catalog changes originating from resource bots.

    Every customer-visible catalog mutation (new product, price change,
    metadata update, disablement/removal) must be proposed via a CatalogChange
    and explicitly approved by an administrator before modifying the official
    Product table.
    """

    __tablename__ = "catalog_changes"
    __table_args__ = (
        Index("ix_catalog_changes_status", "status"),
        Index("ix_catalog_changes_provider_status", "provider_id", "status"),
        Index("ix_catalog_changes_product_id", "product_id"),
        Index("ix_catalog_changes_type_status", "change_type", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("supplier_providers.id"), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    supplier_product_id: Mapped[str] = mapped_column(String(255), nullable=False)

    # change_type: NEW_PRODUCT | PRICE_CHANGE | PRODUCT_UPDATE | PRODUCT_DISABLE | PRODUCT_REMOVE
    change_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # status: PENDING | APPROVED | REJECTED | STALE
    status: Mapped[str] = mapped_column(String(20), default="PENDING", server_default="PENDING", nullable=False)

    current_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    proposed_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    provider: Mapped["Provider"] = relationship()
    product: Mapped["Product | None"] = relationship()


class PricingRule(Base):
    __tablename__ = "pricing_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), unique=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    markup_type: Mapped[str] = mapped_column(String(20), nullable=False)
    markup_value: Mapped[Decimal] = mapped_column(money, nullable=False)
    payment_fee_percent: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    risk_reserve: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    minimum_profit: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


class CheckoutSession(Base):
    __tablename__ = "checkout_sessions"
    __table_args__ = (Index("ix_checkout_sessions_user_state", "telegram_user_id", "state"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state: Mapped[str] = mapped_column(String(30), default="ACTIVE", nullable=False)
    wallet_method: Mapped[str | None] = mapped_column(String(20))
    # Phase 4: team_invite input collection.
    # collected_inputs: validated inputs collected from the customer during checkout.
    # Sensitive — NEVER log values. Cleared after Order is created.
    collected_inputs: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}", nullable=False)
    # pending_input_field: the field name currently being collected (e.g. "email").
    # NULL when not in active input-collection mode.
    pending_input_field: Mapped[str | None] = mapped_column(String(60), nullable=True)
    promocode_id: Mapped[int | None] = mapped_column(ForeignKey("promocodes.id", ondelete="SET NULL"), nullable=True)
    discount_amount: Mapped[Decimal] = mapped_column(money, default=Decimal("0.00"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    promocode: Mapped["PromoCode | None"] = relationship()


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("internal_order_id", name="uq_orders_internal_id"),
        Index("ix_orders_user_created", "user_id", "created_at"),
        Index("ix_orders_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    internal_order_id: Mapped[str] = mapped_column(String(40), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    checkout_session_id: Mapped[str | None] = mapped_column(ForeignKey("checkout_sessions.id"), unique=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    fulfillment_source: Mapped[str] = mapped_column(
        String(24), default="SUPPLIER", server_default="SUPPLIER", nullable=False
    )
    customer_price: Mapped[Decimal] = mapped_column(money, nullable=False)
    customer_amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    supplier_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    payment_fee: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    risk_reserve: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    gross_profit: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    net_profit: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    delivery_result: Mapped[dict | None] = mapped_column(JSON)
    # Promo code discount columns
    promocode_id: Mapped[int | None] = mapped_column(ForeignKey("promocodes.id", ondelete="SET NULL"), nullable=True)
    discount_amount: Mapped[Decimal] = mapped_column(money, default=Decimal("0.00"), nullable=False)
    original_amount: Mapped[Decimal | None] = mapped_column(money, nullable=True)
    # ---- Financial snapshot — captured at order creation, NEVER recalculated ----
    # These fields record the exact values used to price this order.
    # Historical orders must be read from these columns; current supplier price,
    # exchange rate, or pricing-rule changes must never alter them.
    supplier_cost_usdt: Mapped[Decimal | None] = mapped_column(money)
    exchange_rate_snapshot: Mapped[Decimal | None] = mapped_column(money)
    supplier_cost_egp: Mapped[Decimal | None] = mapped_column(money)
    gateway_fee_egp: Mapped[Decimal | None] = mapped_column(money)
    risk_reserve_egp: Mapped[Decimal | None] = mapped_column(money)
    customer_price_egp: Mapped[Decimal | None] = mapped_column(money)
    profit_egp: Mapped[Decimal | None] = mapped_column(money)
    # ---- End financial snapshot ----
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # Phase 4: team_invite buyer inputs.
    # collected_inputs: authoritative copy of buyer inputs, set at order creation from
    # CheckoutSession.collected_inputs. Passed to the supplier API at fulfillment time.
    # Sensitive — NEVER log values. Retained for admin audit; a future retention policy
    # may clear this column after a defined period post-fulfillment.
    collected_inputs: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}", nullable=False)
    # awaiting_input_correction: True when the order is in FULFILLMENT_REVIEW because
    # the supplier returned input_rejected. Set False after successful correction,
    # cancellation request, or terminal state. NEVER leave True on a terminal order.
    awaiting_input_correction: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)

    # ---------------------------------------------------------------------------
    # Provider Funding Architecture — Phase 1 columns
    # ---------------------------------------------------------------------------
    # funding_mode: captured at order creation from the active ProviderFundingSettings.
    # IMMUTABLE after creation — never update this on an existing order.
    # PROVIDER_WALLET → legacy/existing behavior; provider's own wallet funds the order.
    # BINANCE_JIT     → store Binance Pay wallet funds the provider just-in-time.
    # All historical orders (before migration) default to PROVIDER_WALLET via server_default.
    funding_mode: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default=FundingMode.PROVIDER_WALLET.value,
        server_default=FundingMode.PROVIDER_WALLET.value,
    )

    # funding_status: tracks the BINANCE_JIT funding lifecycle (separate from order status).
    # NULL  → PROVIDER_WALLET order; no JIT funding lifecycle applies.
    # Non-NULL → see OrderFundingStatus enum in state_machine.py.
    # Populated and transitioned in Phase 6.
    funding_status: Mapped[str | None] = mapped_column(String(30), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    payment_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="orders")
    product: Mapped[Product] = relationship()
    payment: Mapped["Payment | None"] = relationship(back_populates="order", uselist=False)
    supplier_order: Mapped["SupplierOrder | None"] = relationship(back_populates="order", uselist=False)
    promocode: Mapped["PromoCode | None"] = relationship()
    promocode_usage: Mapped["PromoCodeUsage | None"] = relationship(back_populates="order", uselist=False)
    fulfillment_allocations: Mapped[list["OrderFulfillmentAllocation"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="OrderFulfillmentAllocation.id.asc()",
    )


class OwnStockItem(Base):
    """One privately held code or link available for a product's own-stock delivery."""

    __tablename__ = "own_stock_items"
    __table_args__ = (
        UniqueConstraint("product_id", "delivery_value", name="uq_own_stock_product_value"),
        Index("ix_own_stock_product_status", "product_id", "status"),
        Index("ix_own_stock_reserved_checkout", "reserved_checkout_session_id"),
        Index("ix_own_stock_reserved_order", "reserved_order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    delivery_value: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="AVAILABLE", server_default="AVAILABLE", nullable=False)
    reserved_checkout_session_id: Mapped[str | None] = mapped_column(
        ForeignKey("checkout_sessions.id", ondelete="SET NULL"), nullable=True
    )
    reserved_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    reserved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_payments_idempotency"),
        UniqueConstraint("gateway_transaction_id", name="uq_payments_gateway_tx",),
        UniqueConstraint("gateway_reference", name="uq_payments_gateway_ref"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    gateway_transaction_id: Mapped[str | None] = mapped_column(String(255))
    gateway_reference: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    wallet_method: Mapped[str] = mapped_column(String(20), nullable=False)
    wallet_number_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    crypto_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    crypto_currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    exchange_rate_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    rate_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_transaction_id: Mapped[str | None] = mapped_column(String(255))
    provider_status: Mapped[str | None] = mapped_column(String(40))
    raw_response: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    order: Mapped[Order] = relationship(back_populates="payment")


class PaymentEvent(Base):
    __tablename__ = "payment_events"
    __table_args__ = (UniqueConstraint("event_id", name="uq_payment_events_event_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))
    gateway_transaction_id: Mapped[str | None] = mapped_column(String(255))
    gateway_reference: Mapped[str | None] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class SupplierOrder(Base):
    __tablename__ = "supplier_orders"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_supplier_orders_idempotency"),
        UniqueConstraint("supplier_order_id", name="uq_supplier_orders_supplier_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, nullable=False)
    # provider_id records which supplier API placed (and must poll) this order.
    # Default 1 = InsightX. Phase 3 will make the fulfillment service use this
    # to route polling to the correct provider. For now (Phase 2) all existing
    # fulfillment paths keep defaulting to InsightX (provider 1).
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_providers.id"),
        nullable=False,
        default=1,
        server_default="1",
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    supplier_order_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(40), default="PENDING", nullable=False)
    supplier_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    supplier_response: Mapped[dict | None] = mapped_column(JSON)
    delivery_result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    order: Mapped[Order] = relationship(back_populates="supplier_order")
    provider: Mapped["Provider"] = relationship()


class PaymentTransaction(Base):
    __tablename__ = "payment_transactions"
    __table_args__ = (UniqueConstraint("payment_id", name="uq_payment_transactions_payment"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    payment_fee: Mapped[Decimal] = mapped_column(money, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    gateway_transaction_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class SupplierTransaction(Base):
    __tablename__ = "supplier_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    supplier_order_id: Mapped[int] = mapped_column(ForeignKey("supplier_orders.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class OrderFulfillmentAllocation(Base):
    """Fulfillment allocation tracking for orders, supporting multi-provider / split fulfillment.

    Records the exact breakdown of how an order was fulfilled across supplier products:
    For a single-provider order: 1 allocation record with allocation quantity = order.quantity.
    For a split-fulfillment order: N allocation records whose quantities sum to order.quantity.
    """

    __tablename__ = "order_fulfillment_allocations"
    __table_args__ = (
        Index("ix_fulfillment_allocations_order", "order_id"),
        Index("ix_fulfillment_allocations_child", "child_product_id"),
        Index("ix_fulfillment_allocations_provider", "provider_id"),
        Index("ix_fulfillment_allocations_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    child_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    provider_id: Mapped[int] = mapped_column(ForeignKey("supplier_providers.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    supplier_order_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING", nullable=False)
    delivery_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    order: Mapped["Order"] = relationship(back_populates="fulfillment_allocations")
    child_product: Mapped["Product"] = relationship()
    provider: Mapped["Provider"] = relationship()


class RefundTransaction(Base):
    __tablename__ = "refund_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    gateway_refund_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("order_id", "notification_type", "channel", "recipient", name="uq_notification_delivery"),
        UniqueConstraint("idempotency_key", name="uq_notification_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    notification_type: Mapped[str] = mapped_column(String(60), nullable=False)
    channel: Mapped[str] = mapped_column(String(30), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    # --- purchase notification fields (migration 0016) ---
    # Telegram message_id returned by sendMessage(); used for reply threading.
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Timestamp when status transitions to SENDING; used for staleness detection.
    sending_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Snapshotted Telegram forum topic ID (for group notifications only).
    message_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Per-event idempotency key; NULL for customer notifications (no constraint impact).
    # Format: "{order_id}:PURCHASE_PAID" or "giveaway:{giveaway_id}:{EVENT}[:{winner_id}]"
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    # --- giveaway admin notification fields (migration 0017) ---
    giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"), nullable=True)
    giveaway_winner_id: Mapped[int | None] = mapped_column(ForeignKey("giveaway_winners.id", ondelete="SET NULL"), nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    order: Mapped["Order | None"] = relationship()
    giveaway: Mapped["Giveaway | None"] = relationship()
    giveaway_winner: Mapped["GiveawayWinner | None"] = relationship()



class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str | None] = mapped_column(String(32))
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PricingSettings(Base):
    """Singleton table (always id=1) storing admin-configurable global pricing parameters.

    When a row exists, the pricing engine uses these values instead of the .env defaults.
    Changes are immutable once committed; each update creates a new AuditLog entry recording
    the old value, new value, timestamp, and admin identity.

    Invariants:
        - default_markup_percent >= 0 (validated in service layer)
        - min_profit_egp >= 0
        - estimated_gateway_fee_percent >= 0 and < 100
        - risk_reserve_egp >= 0
        - These values affect FUTURE pricing only. Existing Order snapshots are never modified.
    """

    __tablename__ = "pricing_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    # Markup applied to supplier cost to compute the suggested customer price.
    # Stored as a percentage (e.g. 20 means 20%).
    default_markup_percent: Mapped[Decimal] = mapped_column(money, nullable=False)
    # Minimum acceptable profit per unit in EGP.
    # Products whose computed profit falls below this are flagged as unavailable.
    min_profit_egp: Mapped[Decimal] = mapped_column(money, nullable=False)
    # ESTIMATED gateway fee percentage.
    # The Sha7nawy API does NOT document an official fee breakdown.
    # This is an operational estimate; label it clearly in every admin display.
    estimated_gateway_fee_percent: Mapped[Decimal] = mapped_column(money, nullable=False)
    # Risk reserve in EGP added per unit to protect against price drift and losses.
    risk_reserve_egp: Mapped[Decimal] = mapped_column(money, nullable=False, default=0)

    # USD/EGP exchange rate engine fields
    manual_usd_to_egp_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    live_usd_to_egp_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    rate_mode: Mapped[str] = mapped_column(String(20), default="MANUAL", server_default="MANUAL", nullable=False)
    admin_spread_egp: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"), server_default="0.00", nullable=False)
    live_rate_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    live_rate_source: Mapped[str | None] = mapped_column(String(50), nullable=True)

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    # Telegram user ID of the admin who made the last change, stored as a string.
    # Never store credentials or sensitive identifiers here.
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class PaymentMethodsSettings(Base):
    """Singleton admin controls for payment providers used on future checkouts."""

    __tablename__ = "payment_methods_settings"
    SINGLETON_ID: int = 1

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    sha7nawy_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    cryptobot_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class PromotionsSettings(Base):
    """Singleton table (always id=1) storing admin-configured Promotions text.

    When a row exists, PromotionsService.get_text() returns this custom text.
    When no row exists (or reset), PromotionsService.get_text() falls back to
    the canonical default text.
    """

    __tablename__ = "promotions_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class CustomerNotificationSettings(Base):
    """Singleton table (always id=1) storing new customer notification configuration.

    Controls whether new customer notifications are sent and which Telegram Forum
    Topic thread ID receives them.
    """

    __tablename__ = "customer_notification_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    new_customer_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    topic_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    topic_name: Mapped[str] = mapped_column(String(128), default="👤 New Customers", server_default="👤 New Customers", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class GiveawayNotificationSettings(Base):
    """Singleton table (always id=1) storing giveaway admin notification configuration.

    Controls whether admin giveaway event notifications (CREATED, WINNER_SELECTED,
    PRIZE_DELIVERED, PRIZE_DELIVERY_FAILED, COMPLETED, CANCELLED) are sent to the
    support group.  When enabled=False, enqueue_giveaway_notification() skips silently.
    """

    __tablename__ = "giveaway_notification_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class GiveawayAttemptNotificationSettings(Base):
    """Singleton table (always id=1) storing per-attempt giveaway notification configuration.

    Controls whether admin notifications are sent for every giveaway ticket pick attempt
    (both WIN and LOSS) to a dedicated Telegram Forum Topic separate from lifecycle notifications.
    When enabled=False, enqueue_giveaway_attempt_notification() skips silently.
    """

    __tablename__ = "giveaway_attempt_notification_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    topic_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    topic_name: Mapped[str] = mapped_column(String(128), default="🎟 Giveaway Attempts", server_default="🎟 Giveaway Attempts", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class LuckAttemptNotificationSettings(Base):
    """Singleton table (always id=1) storing per-attempt luck event notification configuration.

    Controls whether admin notifications are sent for every luck event play attempt
    (both WIN and LOSS) to a dedicated Telegram Forum Topic.
    When enabled=False, enqueue_luck_attempt_notification() skips silently.
    """

    __tablename__ = "luck_attempt_notification_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    topic_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    topic_name: Mapped[str] = mapped_column(String(128), default="🎲 Luck Event Attempts", server_default="🎲 Luck Event Attempts", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class ProviderFundingSettings(Base):
    """Singleton table (always id=1) storing the global provider funding configuration.

    Follows the established PricingSettings/PromotionsSettings singleton pattern.

    When a row exists, the funding engine reads from here.
    When no row exists (fresh install), the funding engine falls back to
    FundingMode.PROVIDER_WALLET (safe default — no behavior change).

    Design invariants:
        - funding_mode change affects FUTURE orders only.
          Existing orders retain the funding_mode captured at their creation time.
        - Only PROVIDER_WALLET is active in Phase 1.
          BINANCE_JIT requires additional configuration (binance_uid per provider,
          Binance API credentials) and becomes fully operational in Phase 6.
        - binance_safety_reserve_usdt: minimum USDT balance that must remain available
          in the Binance funding wallet above active reservations.
          Configurable; enforced by the financial reservation service (Phase 2+).
        - Changes are tracked via AuditLog (actor_type='admin',
          event_type='PROVIDER_FUNDING_SETTINGS_CHANGED').
    """

    __tablename__ = "provider_funding_settings"
    SINGLETON_ID: int = 1  # class constant, not a column

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    # Current active funding mode.
    # PROVIDER_WALLET (default): existing behavior — provider wallet pays for orders.
    # BINANCE_JIT: store Binance Pay wallet funds providers just-in-time at fulfillment.
    funding_mode: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default=FundingMode.PROVIDER_WALLET.value,
        server_default=FundingMode.PROVIDER_WALLET.value,
    )

    # Minimum USDT balance reserved as a safety buffer in the Binance wallet.
    # The financial reservation service will only permit new reservations if the
    # Binance balance MINUS active reservations exceeds this threshold.
    # Precision: 8 decimal places (USDT standard precision).
    binance_safety_reserve_usdt: Mapped[Decimal] = mapped_column(
        Numeric(18, 8, asdecimal=True),
        nullable=False,
        default=Decimal("10.00000000"),
        server_default="10.00000000",
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    # Telegram user ID or admin username of the last modifier.
    # Not a credential — used for audit display only.
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


# ---------------------------------------------------------------------------
# Support Relay Models
# ---------------------------------------------------------------------------


class SupportConversation(Base):
    """One logical support thread per customer.

    Lifecycle: OPEN → CLOSED via /close command.
    A new message after closure creates a NEW conversation; the closed one is
    preserved for audit/history.

    Invariants:
        - customer_telegram_id uniquely identifies the customer (Telegram numeric ID).
        - status is always OPEN or CLOSED.
        - assigned_admin_id is set when an admin explicitly claims the conversation
          (reserved for future use — not enforced in phase 1).
    """

    __tablename__ = "support_conversations"
    __table_args__ = (
        Index("ix_support_conversations_customer", "customer_telegram_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="OPEN", nullable=False)
    assigned_admin_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # support_topic_id: Telegram Forum Topic message_thread_id for this conversation.
    # NULL for conversations created before Forum Topics were enabled, or when the
    # support chat is not a Telegram Forum supergroup.
    # Source of truth: always the database.  Never re-discover from topic title.
    support_topic_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    messages: Mapped[list["SupportMessage"]] = relationship(back_populates="conversation")


class SupportMessage(Base):
    """One relayed message within a support conversation.

    The canonical relay mapping is:
        (support_chat_id, support_message_id) → customer_telegram_id

    When an admin replies to the message at support_message_id in support_chat_id,
    the bot resolves the matching SupportMessage row and delivers the admin's
    response to customer_telegram_id.

    Direction:
        INBOUND  — customer → support chat (bot copied the customer's message)
        OUTBOUND — support chat → customer (bot forwarded admin reply)

    Idempotency:
        UniqueConstraint(support_chat_id, support_message_id) prevents the same
        Telegram update from creating duplicate rows even if delivered twice.
    """

    __tablename__ = "support_messages"
    __table_args__ = (
        UniqueConstraint("support_chat_id", "support_message_id", name="uq_support_messages_chat_msg"),
        Index("ix_support_messages_conversation", "conversation_id"),
        Index("ix_support_messages_customer", "customer_telegram_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("support_conversations.id"), nullable=False)
    customer_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # customer_message_id: the message_id in the customer's private chat with the Support Bot.
    # NULL for OUTBOUND messages (admin reply) — those originate from support chat.
    customer_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    support_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # support_message_id: the message_id of the copied/sent message in the support chat.
    # This is the message the admin presses Reply on.
    support_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # INBOUND | OUTBOUND
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    conversation: Mapped["SupportConversation"] = relationship(back_populates="messages")


class SupportPurchaseInquiry(Base):
    """A customer request to purchase an item through support.

    The inquiry is separate from an Order because payment is not collected by
    store checkout. Support confirms the offer, collects payment, and delivers
    the product manually.
    """

    __tablename__ = "support_purchase_inquiries"
    __table_args__ = (
        Index("ix_support_purchase_inquiries_status_created", "status", "created_at"),
        Index("ix_support_purchase_inquiries_customer_created", "telegram_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="NEW", server_default="NEW")
    admin_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    support_conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("support_conversations.id", ondelete="SET NULL"), nullable=True
    )
    support_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    support_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    handled_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    customer: Mapped["User | None"] = relationship()
    product: Mapped["Product | None"] = relationship()
    support_conversation: Mapped["SupportConversation | None"] = relationship()
    handled_by_admin: Mapped["AdminUser | None"] = relationship()


class Giveaway(Base):
    __tablename__ = "giveaways"
    __table_args__ = (
        CheckConstraint("winner_count >= 1 AND ticket_count >= 1 AND winner_count <= ticket_count", name="chk_giveaways_counts"),
        Index("ix_giveaways_status", "status"),
        Index("ix_giveaways_status_dates", "status", "starts_at", "ends_at"),
        Index("ix_giveaways_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    prize_type: Mapped[str] = mapped_column(String(30), default="PRODUCT", server_default="PRODUCT", nullable=False)
    winner_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    winner_count: Mapped[int] = mapped_column(Integer, nullable=False)
    ticket_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=GiveawayStatus.DRAFT.value, server_default="DRAFT", nullable=False)
    auto_broadcast_winners: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=3600, server_default="3600", nullable=False)
    bonus_cooldown_seconds: Mapped[int] = mapped_column(Integer, default=300, server_default="300", nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    product: Mapped["Product | None"] = relationship()
    tickets: Mapped[list["GiveawayTicket"]] = relationship(back_populates="giveaway", cascade="all, delete-orphan")
    participants: Mapped[list["GiveawayParticipant"]] = relationship(back_populates="giveaway", cascade="all, delete-orphan")
    winners: Mapped[list["GiveawayWinner"]] = relationship(back_populates="giveaway", cascade="all, delete-orphan")
    attempts: Mapped[list["GiveawayAttempt"]] = relationship(back_populates="giveaway", cascade="all, delete-orphan")


class GiveawayTicket(Base):
    __tablename__ = "giveaway_tickets"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "number", name="uq_giveaway_tickets_gw_num"),
        Index("ix_giveaway_tickets_winner_claimed", "giveaway_id", "is_winner", "claimed_by_user_id"),
        Index("ix_giveaway_tickets_claimed_user", "claimed_by_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id", ondelete="CASCADE"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    is_winner: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    claimed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    giveaway: Mapped["Giveaway"] = relationship(back_populates="tickets")
    claimed_by: Mapped["User | None"] = relationship()
    winner_record: Mapped["GiveawayWinner | None"] = relationship(back_populates="ticket", uselist=False)


class GiveawayParticipant(Base):
    __tablename__ = "giveaway_participants"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_participants_gw_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    last_attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    last_free_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_bonus_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_winner: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    giveaway: Mapped["Giveaway"] = relationship(back_populates="participants")
    user: Mapped["User"] = relationship()


class GiveawayWinner(Base):
    __tablename__ = "giveaway_winners"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_winners_gw_user"),
        UniqueConstraint("ticket_id", name="uq_giveaway_winners_ticket"),
        UniqueConstraint("order_id", name="uq_giveaway_winners_order"),
        Index("ix_giveaway_winners_gw_status", "giveaway_id", "fulfillment_status"),
        Index("ix_giveaway_winners_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id", ondelete="RESTRICT"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("giveaway_tickets.id", ondelete="RESTRICT"), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    fulfillment_status: Mapped[str] = mapped_column(String(30), default="PENDING", server_default="PENDING", nullable=False)
    won_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    giveaway: Mapped["Giveaway"] = relationship(back_populates="winners")
    user: Mapped["User"] = relationship()
    ticket: Mapped["GiveawayTicket"] = relationship(back_populates="winner_record")
    product: Mapped["Product | None"] = relationship()
    order: Mapped["Order | None"] = relationship()


class GiveawayAttempt(Base):
    __tablename__ = "giveaway_attempts"
    __table_args__ = (
        Index("ix_giveaway_attempts_gw_user_time", "giveaway_id", "user_id", "attempted_at"),
        Index("ix_giveaway_attempts_gw_result", "giveaway_id", "result"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    ticket_number: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)  # WIN, LOSS, ALREADY_CLAIMED
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    giveaway: Mapped["Giveaway"] = relationship(back_populates="attempts")
    user: Mapped["User"] = relationship()


# ---------------------------------------------------------------------------
# Web Admin Dashboard Models (Phase 1)
# ---------------------------------------------------------------------------


class AdminUser(Base):
    """Administrator user account for Web Admin Dashboard access."""

    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(50), default="superadmin", server_default="superadmin", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True, index=True)

    sessions: Mapped[list["AdminSession"]] = relationship(back_populates="admin_user", cascade="all, delete-orphan")
    audit_logs: Mapped[list["AdminAuditLog"]] = relationship(back_populates="admin_user")
    telegram_login_tickets: Mapped[list["AdminTelegramLoginTicket"]] = relationship(
        back_populates="admin_user", cascade="all, delete-orphan"
    )


class AdminSession(Base):
    """Server-side session for an authenticated web administrator."""

    __tablename__ = "admin_sessions"
    __table_args__ = (
        Index("ix_admin_sessions_token_hash", "session_token_hash"),
        Index("ix_admin_sessions_user_id", "admin_user_id"),
        Index("ix_admin_sessions_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)

    admin_user: Mapped["AdminUser"] = relationship(back_populates="sessions")


class AdminAuditLog(Base):
    """Audit trail recording all security and administrative operations performed by admins."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_logs_action", "action"),
        Index("ix_admin_audit_logs_user_id", "admin_user_id"),
        Index("ix_admin_audit_logs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_user_id: Mapped[int | None] = mapped_column(ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    admin_user: Mapped["AdminUser | None"] = relationship(back_populates="audit_logs")


class AdminTelegramLoginTicket(Base):
    """Short-lived, single-use login ticket for Telegram-to-Web Admin Dashboard authentication."""

    __tablename__ = "admin_telegram_login_tickets"
    __table_args__ = (
        Index("ix_admin_tg_tickets_ticket_hash", "ticket_hash", unique=True),
        Index("ix_admin_tg_tickets_expires_at", "expires_at"),
        Index("ix_admin_tg_tickets_tg_uid", "telegram_user_id"),
        Index("ix_admin_tg_tickets_admin_uid", "admin_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    admin_user: Mapped["AdminUser"] = relationship(back_populates="telegram_login_tickets")


# ---------------------------------------------------------------------------
# Referral & Instant Giveaway Chance Models
# ---------------------------------------------------------------------------


class ReferralSettings(Base):
    """Singleton table (always id=1) storing admin-configurable referral and lucky box parameters."""

    __tablename__ = "referral_settings"
    SINGLETON_ID: int = 1

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Tier 1 (On Friend Join)
    tier1_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tier1_reward_mode: Mapped[str] = mapped_column(String(20), default="LUCKY_BOX", server_default="LUCKY_BOX", nullable=False)  # "GIVEAWAY", "LUCKY_BOX", or "WALLET"
    tier1_giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"), nullable=True)
    tier1_reward_friend: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    tier1_wallet_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), default=Decimal("0.00"), server_default="0.00", nullable=False)
    tier1_wallet_friend_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), default=Decimal("0.00"), server_default="0.00", nullable=False)
    tier1_win_rate_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("15.00"), nullable=False)
    tier1_daily_cap: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    tier1_prize_text: Mapped[str] = mapped_column(Text, default="5% Discount Code: WELCOME5", nullable=False)

    # Tier 2 (Gold / On First Order)
    tier2_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tier2_min_order_amount: Mapped[Decimal] = mapped_column(money, default=Decimal("50.00"), nullable=False)
    tier2_win_rate_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("100.00"), nullable=False)
    tier2_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    tier2_reward_friend: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Anti-Fraud
    anti_fraud_same_phone: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")

    product: Mapped["Product | None"] = relationship()
    giveaway: Mapped["Giveaway | None"] = relationship(foreign_keys=[tier1_giveaway_id])


class Referral(Base):
    """Represents a referral relationship between an inviter (referrer) and a new user (referee)."""

    __tablename__ = "referrals"
    __table_args__ = (
        Index("ix_referrals_referrer_id", "referrer_id"),
        Index("ix_referrals_referee_id", "referee_id", unique=True),
        Index("ix_referrals_status", "status"),
        Index("ix_referrals_tier1_reward_status", "tier1_reward_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    referee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)  # PENDING, CONVERTED, REJECTED
    tier1_reward_status: Mapped[str] = mapped_column(String(30), default="NONE", server_default="NONE", nullable=False)  # NONE, ISSUED, CAPPED, SKIPPED, DISABLED
    qualifying_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    converted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    referrer: Mapped["User"] = relationship(foreign_keys=[referrer_id])
    referee: Mapped["User"] = relationship(foreign_keys=[referee_id])
    qualifying_order: Mapped["Order | None"] = relationship(foreign_keys=[qualifying_order_id])
    chances: Mapped[list["ReferralChance"]] = relationship(back_populates="referral", cascade="all, delete-orphan")


class ReferralChance(Base):
    """A spin / box pick chance or giveaway ticket granted to a user."""

    __tablename__ = "referral_chances"
    __table_args__ = (
        Index("ix_ref_chances_user_status", "user_id", "status"),
        Index("ix_ref_chances_tier", "tier"),
        Index("ix_ref_chances_giveaway_id", "giveaway_id"),
        Index("ix_ref_chances_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    referral_id: Mapped[int | None] = mapped_column(ForeignKey("referrals.id", ondelete="CASCADE"), nullable=True)
    promocode_id: Mapped[int | None] = mapped_column(ForeignKey("promocodes.id", ondelete="SET NULL"), nullable=True)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)  # SILVER, GOLD, GIVEAWAY
    giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="AVAILABLE", nullable=False)  # AVAILABLE, CLAIMED, EXPIRED
    result: Mapped[str | None] = mapped_column(String(20), nullable=True)  # WIN, LOSS
    reward_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    reward_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_box: Mapped[int | None] = mapped_column(Integer, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    user: Mapped["User"] = relationship()
    referral: Mapped["Referral | None"] = relationship(back_populates="chances")
    giveaway: Mapped["Giveaway | None"] = relationship(foreign_keys=[giveaway_id])
    reward_order: Mapped["Order | None"] = relationship()
    promocode: Mapped["PromoCode | None"] = relationship()


class ReferralCompetition(Base):
    """Admin-configured Referral Sprint Competition.

    The first participant whose valid referral count reaches target_referrals
    strictly within [starts_at, ends_at] atomically wins the configured reward.
    """

    __tablename__ = "referral_competitions"
    __table_args__ = (
        Index("ix_referral_competitions_status", "status"),
        Index("ix_referral_competitions_dates", "starts_at", "ends_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # status: SCHEDULED, ACTIVE, COMPLETED, EXPIRED, CANCELLED
    status: Mapped[str] = mapped_column(String(30), default="SCHEDULED", server_default="SCHEDULED", nullable=False)

    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    target_referrals: Mapped[int] = mapped_column(Integer, nullable=False)

    # reward_type: WALLET, GIVEAWAY, LUCKY_BOX, PROMO_CODE
    reward_type: Mapped[str] = mapped_column(String(30), default="WALLET", server_default="WALLET", nullable=False)
    reward_config: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}", nullable=False)

    # announcement_mode: OFF, MANUAL_DRAFT, AUTO_BROADCAST
    announcement_mode: Mapped[str] = mapped_column(String(30), default="MANUAL_DRAFT", server_default="MANUAL_DRAFT", nullable=False)

    # Winner information
    winner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    winner_reached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    winner_referral_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Reward execution tracking (idempotency & audit)
    # reward_status: NONE, PENDING, GRANTED, FAILED
    reward_status: Mapped[str] = mapped_column(String(30), default="NONE", server_default="NONE", nullable=False)
    reward_reference: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Announcement execution tracking
    # announcement_status: NONE, DRAFT_CREATED, BROADCAST_SENT, FAILED
    announcement_status: Mapped[str] = mapped_column(String(30), default="NONE", server_default="NONE", nullable=False)

    # Metadata
    created_by: Mapped[int | None] = mapped_column(ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    winner: Mapped["User | None"] = relationship(foreign_keys=[winner_user_id])
    creator: Mapped["AdminUser | None"] = relationship(foreign_keys=[created_by])


# ---------------------------------------------------------------------------
# Promo Code & Coupon Engine Models
# ---------------------------------------------------------------------------


class PromoCode(Base):
    """Discount coupon code configurable by administrators."""

    __tablename__ = "promocodes"
    __table_args__ = (
        UniqueConstraint("code", name="uq_promocodes_code"),
        Index("ix_promocodes_code", "code"),
        Index("ix_promocodes_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reward_type: Mapped[str] = mapped_column(String(30), default="DISCOUNT", server_default="DISCOUNT", nullable=False)  # DISCOUNT, GIVEAWAY_CHANCE, PRODUCT, MESSAGE
    giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"), nullable=True)
    giveaway_chance_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    reward_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    reward_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    exhausted_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    discount_type: Mapped[str] = mapped_column(String(20), default="FIXED_AMOUNT", nullable=False)  # PERCENTAGE, FIXED_AMOUNT
    discount_value: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    max_discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    min_order_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_uses_per_user: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allow_below_cost: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applicable_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    applicable_category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), default="system", nullable=False)

    product: Mapped["Product | None"] = relationship(foreign_keys=[applicable_product_id])
    category: Mapped["Category | None"] = relationship(foreign_keys=[applicable_category_id])
    giveaway: Mapped["Giveaway | None"] = relationship(foreign_keys=[giveaway_id])
    reward_product: Mapped["Product | None"] = relationship(foreign_keys=[reward_product_id])
    usages: Mapped[list["PromoCodeUsage"]] = relationship(back_populates="promocode", cascade="all, delete-orphan")


class PromoCodeUsage(Base):
    """Historical ledger record of each applied promo code discount."""

    __tablename__ = "promocode_usages"
    __table_args__ = (
        UniqueConstraint("promocode_id", "order_id", name="uq_promocode_usages_promo_order"),
        Index("ix_promocode_usages_promocode_id", "promocode_id"),
        Index("ix_promocode_usages_user_id", "user_id"),
        Index("ix_promocode_usages_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    promocode_id: Mapped[int] = mapped_column(ForeignKey("promocodes.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    reward_details: Mapped[str | None] = mapped_column(String(255), nullable=True)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    promocode: Mapped["PromoCode"] = relationship(back_populates="usages")
    user: Mapped["User"] = relationship()
    order: Mapped["Order | None"] = relationship(back_populates="promocode_usage")


class BroadcastPreset(Base):
    """Customizable broadcast template for automated major product actions."""

    __tablename__ = "broadcast_presets"
    __table_args__ = (
        Index("ix_broadcast_presets_event_type", "event_type", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # event_type: NEW_PRODUCT | PRICE_DROP | BACK_IN_STOCK | PROMOTION
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    button_text_template: Mapped[str] = mapped_column(String(100), default="🛒 Order Now", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    auto_broadcast: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


class BroadcastDraft(Base):
    """Pending or sent broadcast drafts waiting for or reviewed by an admin."""

    __tablename__ = "broadcast_drafts"
    __table_args__ = (
        Index("ix_broadcast_drafts_status", "status"),
        Index("ix_broadcast_drafts_product_id", "product_id"),
        Index("ix_broadcast_drafts_event_type", "event_type"),
        Index("ix_broadcast_drafts_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # event_type: NEW_PRODUCT | PRICE_DROP | BACK_IN_STOCK | PROMOTION | MANUAL
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    # status: PENDING_APPROVAL | APPROVED | SENT | SUPERSEDED | DISMISSED
    status: Mapped[str] = mapped_column(String(30), default="PENDING_APPROVAL", server_default="PENDING_APPROVAL", nullable=False)

    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    button_text: Mapped[str | None] = mapped_column(String(100), nullable=True)
    button_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    snapshot_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sent_stats: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)

    product: Mapped["Product | None"] = relationship(foreign_keys=[product_id])
    reviewer: Mapped["AdminUser | None"] = relationship(foreign_keys=[reviewed_by])


class NewUserWelcomeConfig(Base):
    """Singleton table (always id=1) storing New User Welcome message configuration.

    When is_enabled is True, eligible new Telegram customers receive this welcome
    message upon starting the bot for the first time (/start).
    Admin manages this from Admin Dashboard -> Broadcast Center -> New User Welcome.
    """

    __tablename__ = "new_user_welcome_configs"
    SINGLETON_ID: int = 1

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    button_text: Mapped[str | None] = mapped_column(String(100), nullable=True)
    button_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), default="system", server_default="system", nullable=False)


# ---------------------------------------------------------------------------
# Promotional Campaigns & Raffle Engine Models
# ---------------------------------------------------------------------------


class Campaign(Base):
    """Promotional campaign with qualification criteria and raffle draw."""

    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="chk_campaigns_dates"),
        Index("ix_campaigns_status", "status"),
        Index("ix_campaigns_dates", "status", "starts_at", "ends_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    banner_image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default=CampaignStatus.DRAFT.value, server_default="DRAFT", nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    auto_draw_on_end: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    allow_multiple_wins_per_user: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    winner_broadcast_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    rules: Mapped[list["CampaignRule"]] = relationship(back_populates="campaign", cascade="all, delete-orphan")
    prizes: Mapped[list["CampaignPrize"]] = relationship(back_populates="campaign", cascade="all, delete-orphan", order_by="CampaignPrize.rank")
    entries: Mapped[list["CampaignEntry"]] = relationship(back_populates="campaign", cascade="all, delete-orphan")
    participants: Mapped[list["CampaignParticipant"]] = relationship(back_populates="campaign", cascade="all, delete-orphan")
    draw: Mapped["CampaignDraw | None"] = relationship(back_populates="campaign", uselist=False)
    snapshot: Mapped["CampaignDrawSnapshot | None"] = relationship(back_populates="campaign", uselist=False)
    winners: Mapped[list["CampaignWinner"]] = relationship(back_populates="campaign")


class CampaignRule(Base):
    """Qualification rule defining how tickets are earned in a campaign."""

    __tablename__ = "campaign_rules"
    __table_args__ = (
        CheckConstraint("tickets_awarded >= 1", name="chk_campaign_rules_tickets"),
        Index("ix_campaign_rules_campaign_id", "campaign_id"),
        Index("ix_campaign_rules_type", "rule_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)  # ANY_PURCHASE | MIN_SPEND | REFERRAL_JOIN | REFERRAL_PURCHASE
    min_order_amount: Mapped[Decimal | None] = mapped_column(money, nullable=True)
    tickets_awarded: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    max_tickets_per_user: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    campaign: Mapped["Campaign"] = relationship(back_populates="rules")
    entries: Mapped[list["CampaignEntry"]] = relationship(back_populates="rule")


class CampaignPrize(Base):
    """Store product or custom prize offered in a campaign raffle."""

    __tablename__ = "campaign_prizes"
    __table_args__ = (
        CheckConstraint("winner_count >= 1", name="chk_campaign_prizes_winner_count"),
        CheckConstraint("rank >= 1", name="chk_campaign_prizes_rank"),
        Index("ix_campaign_prizes_campaign_rank", "campaign_id", "rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)  # 1st, 2nd, 3rd prize tier
    prize_type: Mapped[str] = mapped_column(String(20), default="PRODUCT", server_default="PRODUCT", nullable=False)  # PRODUCT | CUSTOM
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    prize_title: Mapped[str] = mapped_column(String(255), nullable=False)  # Immutable snapshot title or custom name
    prize_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    prize_image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # Immutable snapshot image or custom URL
    winner_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    campaign: Mapped["Campaign"] = relationship(back_populates="prizes")
    product: Mapped["Product | None"] = relationship(foreign_keys=[product_id])
    winners: Mapped[list["CampaignWinner"]] = relationship(back_populates="prize")


class CampaignEntry(Base):
    """Immutable ledger entry recording each ticket-awarding action."""

    __tablename__ = "campaign_entries"
    __table_args__ = (
        UniqueConstraint("campaign_id", "source_type", "source_id", "rule_id", name="uq_campaign_entries_source_rule"),
        CheckConstraint("tickets_count >= 1", name="chk_campaign_entries_tickets"),
        Index("ix_campaign_entries_campaign_user", "campaign_id", "user_id"),
        Index("ix_campaign_entries_status", "status"),
        Index("ix_campaign_entries_source", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("campaign_rules.id", ondelete="SET NULL"), nullable=True)
    tickets_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)  # ORDER | REFERRAL | MANUAL_ADMIN | PROMO_CODE
    source_id: Mapped[str] = mapped_column(String(100), nullable=False)  # order.id or referral.id or string
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default=CampaignEntryStatus.ACTIVE.value, server_default="ACTIVE", nullable=False
    )  # ACTIVE | VOIDED | REVERSED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    campaign: Mapped["Campaign"] = relationship(back_populates="entries")
    user: Mapped["User"] = relationship()
    rule: Mapped["CampaignRule | None"] = relationship(back_populates="entries")


class CampaignParticipant(Base):
    """Materialized aggregate cache of a user's total active tickets in a campaign."""

    __tablename__ = "campaign_participants"
    __table_args__ = (
        UniqueConstraint("campaign_id", "user_id", name="uq_campaign_participants_user"),
        CheckConstraint("total_tickets >= 0", name="chk_campaign_participants_tickets"),
        Index("ix_campaign_participants_tickets", "campaign_id", "total_tickets"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    total_tickets: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_ticket_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    campaign: Mapped["Campaign"] = relationship(back_populates="participants")
    user: Mapped["User"] = relationship()


class CampaignDrawSnapshot(Base):
    """Immutable frozen snapshot of eligible tickets and cumulative weights prior to draw execution."""

    __tablename__ = "campaign_draw_snapshots"
    __table_args__ = (
        UniqueConstraint("campaign_id", name="uq_campaign_draw_snapshots_campaign"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    total_eligible_participants: Mapped[int] = mapped_column(Integer, nullable=False)
    total_active_tickets: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 hash of canonical snapshot_data
    snapshot_data: Mapped[list] = mapped_column(JSON, nullable=False)  # list of cumulative user intervals
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    campaign: Mapped["Campaign"] = relationship(back_populates="snapshot")
    draw: Mapped["CampaignDraw | None"] = relationship(back_populates="snapshot", uselist=False)


class CampaignDraw(Base):
    """Draw execution record containing cryptographic commit/reveal audit material."""

    __tablename__ = "campaign_draws"
    __table_args__ = (
        UniqueConstraint("campaign_id", name="uq_campaign_draws_campaign"),
        Index("ix_campaign_draws_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("campaign_draw_snapshots.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAWING", server_default="DRAWING", nullable=False)  # DRAWING | COMPLETED | FAILED
    algorithm_version: Mapped[str] = mapped_column(String(30), default="CSPRNG-SHA256-V1", server_default="CSPRNG-SHA256-V1", nullable=False)
    commit_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 of draw parameters before reveal
    pending_secret: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        doc=(
            "Cryptographic draw secret bridging Stage 1 (commitment) and Stage 2 (reveal). "
            "NULL before Stage 1. Populated after Stage 1 COMMIT. "
            "Cleared atomically in Stage 2 COMMIT when revealed_secret is written. "
            "MUST NEVER appear in any API response, log entry, exception message, or draw_metadata JSON."
        ),
    )
    revealed_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)  # Revealed secret post-draw
    # Phase 2: Stage 2 reliability tracking (NOT included in any API response or draw_metadata)
    stage2_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    stage2_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        doc="UTC timestamp when Stage 2 was last claimed for execution. Used by watchdog to detect stale DRAWING rows.",
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        doc="UTC timestamp when Stage 2 completed successfully (status → COMPLETED).",
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_by: Mapped[str] = mapped_column(String(100), default="SYSTEM", server_default="SYSTEM", nullable=False)
    draw_metadata: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    campaign: Mapped["Campaign"] = relationship(back_populates="draw")
    snapshot: Mapped["CampaignDrawSnapshot"] = relationship(back_populates="draw")
    winners: Mapped[list["CampaignWinner"]] = relationship(back_populates="draw", cascade="all, delete-orphan")


class CampaignWinner(Base):
    """Winning selection record linked to a prize and manual support claim lifecycle."""

    __tablename__ = "campaign_winners"
    __table_args__ = (
        UniqueConstraint("draw_id", "prize_id", "winning_ticket_number", name="uq_campaign_winners_draw_ticket"),
        Index("ix_campaign_winners_campaign", "campaign_id"),
        Index("ix_campaign_winners_user", "user_id"),
        Index("ix_campaign_winners_status", "fulfillment_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    draw_id: Mapped[int] = mapped_column(ForeignKey("campaign_draws.id", ondelete="CASCADE"), nullable=False)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    prize_id: Mapped[int] = mapped_column(ForeignKey("campaign_prizes.id", ondelete="RESTRICT"), nullable=False)
    winning_ticket_number: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_reference: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    fulfillment_status: Mapped[str] = mapped_column(
        String(30), default=WinnerClaimStatus.PENDING_CLAIM.value, server_default="PENDING_CLAIM", nullable=False
    )  # PENDING_CLAIM | CONTACTED | CLAIMED | CANCELLED
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    admin_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    draw: Mapped["CampaignDraw"] = relationship(back_populates="winners")
    campaign: Mapped["Campaign"] = relationship(back_populates="winners")
    user: Mapped["User"] = relationship()
    prize: Mapped["CampaignPrize"] = relationship(back_populates="winners")


class ImmutableLedgerError(RuntimeError):
    """Raised when an illegal UPDATE or DELETE operation is attempted on an immutable ledger."""
    pass


class UserWallet(Base):
    __tablename__ = "user_wallets"
    __table_args__ = (
        UniqueConstraint("customer_id", "currency", name="uq_user_wallets_customer_currency"),
        UniqueConstraint("id", "customer_id", "currency", name="uq_user_wallets_composite"),
        CheckConstraint("balance >= 0", name="chk_user_wallets_balance_nonneg"),
        CheckConstraint("locked_balance >= 0", name="chk_user_wallets_locked_nonneg"),
        CheckConstraint("total_earned >= 0", name="chk_user_wallets_earned_nonneg"),
        CheckConstraint("total_spent >= 0", name="chk_user_wallets_spent_nonneg"),
        CheckConstraint("total_withdrawn >= 0", name="chk_user_wallets_withdrawn_nonneg"),
        CheckConstraint("next_sequence >= 1", name="chk_user_wallets_next_seq_pos"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EGP")

    balance: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    locked_balance: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    total_earned: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    total_spent: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    total_withdrawn: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    next_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    user: Mapped["User"] = relationship()
    transactions: Mapped[list["WalletTransaction"]] = relationship(
        back_populates="wallet",
        primaryjoin="UserWallet.id == foreign(WalletTransaction.wallet_id)",
        order_by="WalletTransaction.wallet_sequence",
    )
    deposits: Mapped[list["WalletDeposit"]] = relationship(
        back_populates="wallet",
        primaryjoin="UserWallet.id == foreign(WalletDeposit.wallet_id)",
        order_by="WalletDeposit.created_at.desc()",
    )


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["wallet_id", "customer_id", "currency"],
            ["user_wallets.id", "user_wallets.customer_id", "user_wallets.currency"],
            name="fk_wallet_tx_wallet_composite",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("wallet_id", "wallet_sequence", name="uq_wallet_tx_sequence"),
        UniqueConstraint("reference_type", "reference_id", "type", name="uq_wallet_tx_reference_type"),
        UniqueConstraint("id", "wallet_id", "customer_id", "currency", name="uq_wallet_tx_composite_id"),
        Index(
            "uq_wallet_tx_wallet_idempotency",
            "wallet_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        CheckConstraint("available_delta != 0 OR locked_delta != 0", name="chk_wallet_tx_nonzero_delta"),
        CheckConstraint("balance_after >= 0", name="chk_wallet_tx_balance_after_nonneg"),
        CheckConstraint("locked_balance_after >= 0", name="chk_wallet_tx_locked_after_nonneg"),
        Index("ix_wallet_tx_customer_seq", "customer_id", "wallet_sequence"),
        Index("ix_wallet_tx_ref_lookup", "reference_type", "reference_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EGP")

    wallet_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)

    available_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    locked_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")

    balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    locked_balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)

    type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    reference_type: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    wallet: Mapped["UserWallet"] = relationship(
        back_populates="transactions",
        primaryjoin="foreign(WalletTransaction.wallet_id) == UserWallet.id",
    )
    user: Mapped["User"] = relationship()


class CustomerTicketBalance(Base):
    """Customer-level spendable ticket accounting entity.

    Tracks available, earned, and spent tickets across the system for a given customer.
    Decoupled from currency and specific campaign drawings.
    Rank 8 in the global lock hierarchy (locked before UserWallet at Rank 9).
    """

    __tablename__ = "customer_ticket_balances"
    __table_args__ = (
        CheckConstraint("available_tickets >= 0", name="chk_ticket_balance_available_nonneg"),
        CheckConstraint("total_earned_tickets >= 0", name="chk_ticket_balance_earned_nonneg"),
        CheckConstraint("total_spent_tickets >= 0", name="chk_ticket_balance_spent_nonneg"),
        CheckConstraint("next_sequence >= 1", name="chk_ticket_balance_next_seq_pos"),
        CheckConstraint("available_tickets = total_earned_tickets - total_spent_tickets", name="chk_ticket_balance_equality"),
    )

    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    available_tickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_earned_tickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_spent_tickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    user: Mapped["User"] = relationship()
    tickets: Mapped[list["CustomerTicket"]] = relationship(
        back_populates="balance",
        primaryjoin="CustomerTicketBalance.customer_id == foreign(CustomerTicket.customer_id)",
        order_by="CustomerTicket.ticket_sequence",
    )


class CustomerTicket(Base):
    """Immutable, append-only ticket transaction ledger.

    Every row records a discrete earning (+) or spending (-) ticket mutation.
    Uniqueness on (source_type, source_id) enforces single-use business sources across all customers.
    Uniqueness on (customer_id, ticket_sequence) guarantees contiguous, unbroken per-customer sequencing.
    """

    __tablename__ = "customer_tickets"
    __table_args__ = (
        UniqueConstraint("customer_id", "ticket_sequence", name="uq_customer_ticket_sequence"),
        UniqueConstraint("source_type", "source_id", name="uq_customer_ticket_source"),
        UniqueConstraint("id", "customer_id", name="uq_customer_tickets_id_customer"),
        CheckConstraint("delta != 0", name="chk_customer_ticket_nonzero_delta"),
        CheckConstraint("balance_after >= 0", name="chk_customer_ticket_balance_after_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    ticket_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    balance: Mapped["CustomerTicketBalance"] = relationship(
        back_populates="tickets",
        primaryjoin="foreign(CustomerTicket.customer_id) == CustomerTicketBalance.customer_id",
    )
    user: Mapped["User"] = relationship(overlaps="balance,tickets")


class LuckEvent(Base):
    """Core Luck Event / Instant Prize entity (Wallet Economy v2.7 — Phase 3).

    Rank 3 in the global lock hierarchy (must be acquired BEFORE CustomerTicketBalance at Rank 8
    and UserWallet at Rank 9).
    """

    __tablename__ = "luck_events"
    __table_args__ = (
        CheckConstraint("ticket_cost > 0", name="chk_luck_event_ticket_cost_pos"),
        CheckConstraint("prize_amount > 0", name="chk_luck_event_prize_amount_pos"),
        CheckConstraint("budget_cap >= prize_amount", name="chk_luck_event_budget_gte_prize"),
        CheckConstraint("distributed_budget >= 0", name="chk_luck_event_distributed_nonneg"),
        CheckConstraint("distributed_budget <= budget_cap", name="chk_luck_event_distributed_lte_cap"),
        CheckConstraint("winners_count >= 0", name="chk_luck_event_winners_count_nonneg"),
        CheckConstraint("max_winners IS NULL OR max_winners > 0", name="chk_luck_event_max_winners_pos"),
        CheckConstraint("max_winners IS NULL OR winners_count <= max_winners", name="chk_luck_event_winners_lte_max"),
        CheckConstraint(
            "win_probability_basis_points > 0 AND win_probability_basis_points <= 10000",
            name="chk_luck_event_prob_bps_valid",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'PAUSED', 'EXHAUSTED', 'COMPLETED', 'ARCHIVED')",
            name="chk_luck_event_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT", server_default="DRAFT")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EGP")
    ticket_cost: Mapped[int] = mapped_column(Integer, nullable=False)
    prize_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    budget_cap: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    distributed_budget: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    max_winners: Mapped[int | None] = mapped_column(Integer, nullable=True)
    winners_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_exhausted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    win_probability_basis_points: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    attempts: Mapped[list["LuckEventAttempt"]] = relationship(back_populates="event")


class LuckEventAttempt(Base):
    """Immutable play attempt record for a Luck Event (Wallet Economy v2.7 — Phase 3).

    Root idempotency identity: attempt_id (UUIDv4). Single global uniqueness across all events.
    Records immutable snapshots of event configuration at execution time.
    """

    __tablename__ = "luck_event_attempts"
    __table_args__ = (
        UniqueConstraint("attempt_id", name="uq_luck_event_attempt_id"),
        UniqueConstraint("ticket_id", name="uq_luck_event_attempt_ticket_id"),
        Index(
            "uq_luck_event_attempt_wallet_tx",
            "wallet_tx_id",
            unique=True,
            postgresql_where=text("wallet_tx_id IS NOT NULL"),
            sqlite_where=text("wallet_tx_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["wallet_id", "customer_id", "currency"],
            ["user_wallets.id", "user_wallets.customer_id", "user_wallets.currency"],
            name="fk_luck_attempt_wallet_composite",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["ticket_id", "customer_id"],
            ["customer_tickets.id", "customer_tickets.customer_id"],
            name="fk_luck_attempt_ticket_composite",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["wallet_tx_id", "wallet_id", "customer_id", "currency"],
            ["wallet_transactions.id", "wallet_transactions.wallet_id", "wallet_transactions.customer_id", "wallet_transactions.currency"],
            name="fk_luck_attempt_wallet_tx_composite",
            ondelete="RESTRICT",
        ),
        CheckConstraint("rng_roll >= 1 AND rng_roll <= 10000", name="chk_luck_attempt_roll_range"),
        CheckConstraint("threshold >= 1 AND threshold <= 10000", name="chk_luck_attempt_threshold_range"),
        CheckConstraint("tickets_burned > 0", name="chk_luck_attempt_tickets_burned_pos"),
        CheckConstraint("prize_credited >= 0", name="chk_luck_attempt_prize_nonneg"),
        CheckConstraint(
            "(is_win = TRUE AND prize_credited > 0 AND wallet_tx_id IS NOT NULL) OR "
            "(is_win = FALSE AND prize_credited = 0 AND wallet_tx_id IS NULL)",
            name="chk_luck_attempt_win_prize_parity",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    attempt_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), ForeignKey("luck_events.id", ondelete="RESTRICT"), nullable=False, index=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    wallet_id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    ticket_cost_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    prize_amount_snapshot: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    probability_bps_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    tickets_burned: Mapped[int] = mapped_column(Integer, nullable=False)
    ticket_id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), nullable=False)
    rng_roll: Mapped[int] = mapped_column(Integer, nullable=False)
    threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    is_win: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prize_credited: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False, default=Decimal("0.00"), server_default="0.00")
    wallet_tx_id: Mapped[int | None] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    event: Mapped["LuckEvent"] = relationship(back_populates="attempts")
    user: Mapped["User"] = relationship()
    wallet: Mapped["UserWallet"] = relationship(
        primaryjoin="foreign(LuckEventAttempt.wallet_id) == UserWallet.id",
    )
    ticket: Mapped["CustomerTicket"] = relationship(
        primaryjoin="foreign(LuckEventAttempt.ticket_id) == CustomerTicket.id",
    )
    wallet_tx: Mapped["WalletTransaction | None"] = relationship(
        primaryjoin="foreign(LuckEventAttempt.wallet_tx_id) == WalletTransaction.id",
    )


class OrderTicketRefundSettlement(Base):
    """Immutable record of order ticket refund settlement (Wallet Economy v2.7 — Phase 6)."""

    __tablename__ = "order_ticket_refund_settlements"
    __table_args__ = (
        CheckConstraint("original_earned_tickets >= 0", name="chk_refund_settle_original_nonneg"),
        CheckConstraint("clawback_tickets >= 0", name="chk_refund_settle_clawback_nonneg"),
        CheckConstraint("unrecovered_tickets >= 0", name="chk_refund_settle_unrecovered_nonneg"),
        CheckConstraint("clawback_tickets + unrecovered_tickets = original_earned_tickets", name="chk_refund_settle_math_parity"),
    )

    order_id: Mapped[int] = mapped_column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    original_earned_tickets: Mapped[int] = mapped_column(Integer, nullable=False)
    clawback_tickets: Mapped[int] = mapped_column(Integer, nullable=False)
    unrecovered_tickets: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="SETTLED", server_default="SETTLED", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    order: Mapped["Order"] = relationship()
    customer: Mapped["User"] = relationship()


@event.listens_for(OrderTicketRefundSettlement, "before_update")
def _block_order_ticket_refund_settlement_update(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: OrderTicketRefundSettlement (order_id={target.order_id}) is immutable. UPDATE is prohibited."
    )


@event.listens_for(OrderTicketRefundSettlement, "before_delete")
def _block_order_ticket_refund_settlement_delete(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: OrderTicketRefundSettlement (order_id={target.order_id}) is immutable. DELETE is prohibited."
    )


@event.listens_for(WalletTransaction, "before_update")
def _block_wallet_tx_update(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: WalletTransaction (id={target.id}) is immutable. UPDATE is prohibited."
    )


@event.listens_for(WalletTransaction, "before_delete")
def _block_wallet_tx_delete(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: WalletTransaction (id={target.id}) is immutable. DELETE is prohibited."
    )


@event.listens_for(CustomerTicket, "before_update")
def _block_customer_ticket_update(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: CustomerTicket (id={target.id}) is immutable. UPDATE is prohibited."
    )


@event.listens_for(CustomerTicket, "before_delete")
def _block_customer_ticket_delete(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: CustomerTicket (id={target.id}) is immutable. DELETE is prohibited."
    )


@event.listens_for(LuckEventAttempt, "before_update")
def _block_luck_attempt_update(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: LuckEventAttempt (id={target.id}) is immutable. UPDATE is prohibited."
    )


@event.listens_for(LuckEventAttempt, "before_delete")
def _block_luck_attempt_delete(mapper, connection, target):
    raise ImmutableLedgerError(
        f"PERMISSION DENIED: LuckEventAttempt (id={target.id}) is immutable. DELETE is prohibited."
    )


@event.listens_for(_Session, "do_orm_execute")
def _block_bulk_ledger_mutations(orm_execute_state: ORMExecuteState):
    if orm_execute_state.is_update or orm_execute_state.is_delete:
        immutable_tables = {"wallet_transactions", "customer_tickets", "luck_event_attempts", "order_ticket_refund_settlements"}
        stmt = orm_execute_state.statement
        table_name = getattr(getattr(stmt, "table", None), "name", None)
        is_targeted = False
        target_name = ""
        if table_name in immutable_tables:
            is_targeted = True
            target_name = table_name
        elif hasattr(orm_execute_state, "all_mappers") and orm_execute_state.all_mappers:
            for mapper in orm_execute_state.all_mappers:
                tbl = getattr(mapper.class_, "__tablename__", None)
                if tbl in immutable_tables:
                    is_targeted = True
                    target_name = tbl
                    break
        elif stmt is not None and hasattr(stmt, "locate_all_froms"):
            froms = stmt.locate_all_froms()
            for f in froms:
                tbl = getattr(f, "name", None)
                if tbl in immutable_tables:
                    is_targeted = True
                    target_name = tbl
                    break

        if is_targeted:
            action = "UPDATE" if orm_execute_state.is_update else "DELETE"
            raise ImmutableLedgerError(
                f"PERMISSION DENIED: Bulk {action} on {target_name} is prohibited. Ledger is immutable."
            )


# ---------------------------------------------------------------------------
# Wallet Economy v2.7 — Phase 7B: Customer EGP Wallet Withdrawals
# ---------------------------------------------------------------------------


class WithdrawalRequest(Base):
    __tablename__ = "withdrawal_requests"
    __table_args__ = (
        CheckConstraint("amount > 0.00", name="chk_withdrawal_amount_positive"),
        CheckConstraint("currency = 'EGP'", name="chk_withdrawal_currency_egp"),
        CheckConstraint(
            "status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'PROCESSING', 'PAID', 'FAILED', 'CANCELLED')",
            name="chk_withdrawal_status_valid",
        ),
        CheckConstraint(
            "destination_type IN ('vodafone_cash', 'instapay', 'bank_account')",
            name="chk_withdrawal_destination_type",
        ),
        CheckConstraint(
            "(status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0) "
            "OR (status != 'PAID' AND external_payout_reference IS NULL)",
            name="chk_withdrawal_external_reference_state",
        ),
        CheckConstraint(
            "(status = 'FAILED' AND failure_reason IS NOT NULL AND length(trim(failure_reason)) > 0) "
            "OR (status != 'FAILED')",
            name="chk_withdrawal_failed_reason_mandatory",
        ),
        CheckConstraint(
            "(status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) "
            "OR (status NOT IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)",
            name="chk_withdrawal_terminal_at_consistency",
        ),
        CheckConstraint(
            "(status = 'PAID' AND paid_at IS NOT NULL) "
            "OR (status != 'PAID' AND paid_at IS NULL)",
            name="chk_withdrawal_paid_at_consistency",
        ),
        CheckConstraint(
            "(status IN ('APPROVED', 'PROCESSING', 'PAID', 'FAILED') AND approved_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'REJECTED', 'CANCELLED') AND approved_at IS NULL)",
            name="chk_withdrawal_approved_at_consistency",
        ),
        CheckConstraint(
            "(status IN ('PROCESSING', 'PAID', 'FAILED') AND dispatched_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'CANCELLED') AND dispatched_at IS NULL)",
            name="chk_withdrawal_dispatched_at_consistency",
        ),
        CheckConstraint(
            "(status = 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NOT NULL "
            "AND processing_claimed_at IS NOT NULL "
            "AND claim_expires_at IS NOT NULL) "
            "OR (status != 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NULL "
            "AND processing_claimed_at IS NULL "
            "AND claim_expires_at IS NULL)",
            name="chk_withdrawal_claim_state_consistency",
        ),
        CheckConstraint(
            "(status = 'CANCELLED' AND processed_by_admin_id IS NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'PROCESSING') AND processed_by_admin_id IS NULL) "
            "OR (status IN ('PAID', 'FAILED', 'REJECTED') AND processed_by_admin_id IS NOT NULL)",
            name="chk_withdrawal_processed_admin_consistency",
        ),
        UniqueConstraint("internal_withdrawal_id", name="uq_withdrawal_internal_id"),
        UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency"),
        Index("ix_withdrawal_requests_created_at", text("created_at DESC")),
        Index(
            "ix_withdrawal_requests_terminal_at",
            "customer_id",
            text("terminal_at DESC"),
            postgresql_where=text("terminal_at IS NOT NULL"),
        ),
        Index(
            "ix_withdrawal_requests_active_claim",
            "processing_claimed_by_admin_id",
            "claim_expires_at",
            postgresql_where=text("status = 'PROCESSING'"),
        ),
        Index(
            "uq_withdrawal_external_payout_ref",
            "external_payout_reference",
            unique=True,
            postgresql_where=text("external_payout_reference IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    internal_withdrawal_id: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("user_wallets.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="EGP", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="REQUESTED", nullable=False, index=True)
    destination_type: Mapped[str] = mapped_column(String(32), nullable=False)
    destination_account: Mapped[str] = mapped_column(String(128), nullable=False)
    client_idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    external_payout_reference: Mapped[str | None] = mapped_column(String(256), nullable=True)
    admin_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)
    processing_claimed_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)
    processing_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    customer: Mapped["User"] = relationship()
    wallet: Mapped["UserWallet"] = relationship()
    processed_by_admin: Mapped["AdminUser | None"] = relationship(foreign_keys=[processed_by_admin_id])
    processing_claimed_by_admin: Mapped["AdminUser | None"] = relationship(foreign_keys=[processing_claimed_by_admin_id])

    def is_claim_stale(self, now: datetime) -> bool:
        if not self.claim_expires_at:
            return False
        return now > self.claim_expires_at

    @property
    def masked_destination_account(self) -> str:
        if not self.destination_account:
            return ""
        acc = self.destination_account
        if self.destination_type == "vodafone_cash":
            return acc[:3] + "****" + acc[-4:] if len(acc) >= 7 else "***"
        if self.destination_type == "instapay":
            if "@" in acc:
                user, domain = acc.split("@", 1)
                return (user[0] + "***" + user[-1:] if len(user) > 1 else "*") + "@" + domain
            return acc[:3] + "****" + acc[-4:] if len(acc) >= 7 else "***"
        if self.destination_type == "bank_account":
            if " / " in acc:
                iban, name = acc.split(" / ", 1)
                masked_iban = iban[:4] + "..." + iban[-4:]
                masked_name = name[0] + "***" + name[-1:] if len(name) > 1 else name[:1] + "***"
                return f"{masked_iban} / {masked_name}"
            return acc[:4] + "..." + acc[-4:] if len(acc) >= 8 else "***"
        return "***"


class WalletDeposit(Base):
    __tablename__ = "wallet_deposits"
    __table_args__ = (
        CheckConstraint("amount > 0.00", name="chk_deposit_amount_positive"),
        CheckConstraint("currency = 'EGP'", name="chk_deposit_currency_egp"),
        CheckConstraint(
            "status IN ('PENDING', 'COMPLETED', 'FAILED', 'CANCELLED')",
            name="chk_deposit_status_valid",
        ),
        CheckConstraint(
            "wallet_method IN ('vf_cash', 'or_cash', 'et_cash', 'cryptobot')",
            name="chk_deposit_wallet_method",
        ),
        UniqueConstraint("internal_deposit_id", name="uq_deposit_internal_id"),
        UniqueConstraint("customer_id", "client_idempotency_key", name="uq_deposit_idempotency"),
        Index("ix_wallet_deposits_customer_created", "customer_id", text("created_at DESC")),
        Index("ix_wallet_deposits_status", "status"),
        Index("ix_wallet_deposits_wallet_id", "wallet_id"),
        Index(
            "ix_wallet_deposits_gateway_tx",
            "gateway_transaction_id",
            unique=True,
            sqlite_where=text("gateway_transaction_id IS NOT NULL"),
            postgresql_where=text("gateway_transaction_id IS NOT NULL"),
        ),
        Index(
            "ix_wallet_deposits_gateway_ref",
            "gateway_reference",
            unique=True,
            sqlite_where=text("gateway_reference IS NOT NULL"),
            postgresql_where=text("gateway_reference IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    internal_deposit_id: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("user_wallets.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="EGP", server_default="EGP", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING", nullable=False)
    wallet_method: Mapped[str] = mapped_column(String(20), nullable=False)
    wallet_number_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    deposit_amount_crypto: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    crypto_asset: Mapped[str | None] = mapped_column(String(10), default="USDT", server_default="USDT", nullable=True)
    exchange_rate_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    rate_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gateway_transaction_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gateway_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    raw_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    client_idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    wallet_tx_id: Mapped[int | None] = mapped_column(ForeignKey("wallet_transactions.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    customer: Mapped["User"] = relationship(back_populates="deposits")
    wallet: Mapped["UserWallet"] = relationship(back_populates="deposits")
    wallet_tx: Mapped["WalletTransaction | None"] = relationship()

    @property
    def crypto_amount(self) -> Decimal | None:
        return self.deposit_amount_crypto

    @crypto_amount.setter
    def crypto_amount(self, value: Decimal | None) -> None:
        self.deposit_amount_crypto = value

    @property
    def crypto_currency(self) -> str | None:
        return self.crypto_asset

    @crypto_currency.setter
    def crypto_currency(self, value: str | None) -> None:
        self.crypto_asset = value


# ---------------------------------------------------------------------------
# Provider Funding Architecture — Phase 2: Financial Reservation Ledger
# ---------------------------------------------------------------------------


class JitFundingLock(Base):
    """Singleton lock row used to serialize concurrent reservation decisions.

    Design rationale
    ----------------
    The Binance USDT balance is a SHARED GLOBAL POOL.  When two concurrent
    checkouts both read the available capacity before either has committed
    a reservation, both may see enough capacity and both will reserve —
    over-committing the pool.

    ``SELECT ... FOR UPDATE`` on the single row with id=1 forces all
    concurrent reservation transactions to queue behind one another,
    eliminating the TOCTOU race:

        Transaction A: SELECT id=1 FOR UPDATE  → acquires lock
        Transaction B: SELECT id=1 FOR UPDATE  → BLOCKS until A commits/rolls back
        Transaction A: read active_sum, check, INSERT reservation, COMMIT → releases lock
        Transaction B: unblocks, reads updated active_sum (includes A's reservation)

    This deliberately serializes ALL reservation decisions globally.
    The lock is held only for the duration of the check-and-insert, so
    latency impact is bounded.

    SQLite note: ``with_for_update()`` is silently ignored by SQLAlchemy on
    SQLite.  SQLite's write-ahead-lock provides sufficient protection for
    single-process tests.  The PostgreSQL concurrency test is the authoritative
    evidence for the concurrency invariant.

    This row is created by migration 0043 and must never be deleted.
    """

    __tablename__ = "jit_funding_lock"

    SINGLETON_ID: int = 1

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Monotonic counter incremented on every reservation creation — useful for
    # debugging and reconciliation; not required for correctness.
    reservation_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class FinancialReservation(Base):
    """Persistent ledger of JIT financial reservations against the Binance USDT pool.

    Accounting invariant (enforced by ReservationService):
        SUM(amount_usdt WHERE status IN ('PENDING','CONFIRMED') AND expires_at > NOW())
        <=
        verified_available_capital (supplied by caller — from BinanceBalanceService in Phase 4)

    Concurrency invariant (enforced by JitFundingLock SELECT FOR UPDATE):
        No two concurrent transactions can both pass the capacity check and
        both insert a reservation, because only one transaction at a time
        holds the JitFundingLock row lock.

    Idempotency invariant (enforced by UNIQUE constraint on idempotency_key):
        A retry of the same checkout cannot create a second reservation for
        the same order.  The service returns the existing reservation.

    Per-order uniqueness invariant (enforced by partial unique index):
        An order cannot have two active (PENDING or CONFIRMED) reservations
        simultaneously.
    """

    __tablename__ = "financial_reservations"

    __table_args__ = (
        # Fast accounting query: sum active non-expired reservations
        Index("ix_fin_reservations_status_expires", "status", "expires_at"),
        # Fast lookup by order_id (for cancellation, status checks)
        Index("ix_fin_reservations_order_id", "order_id"),
        # Fast lookup by provider (for reconciliation)
        Index("ix_fin_reservations_provider_id", "provider_id"),
        # Idempotency: one reservation per idempotency key
        UniqueConstraint("idempotency_key", name="uq_fin_reservations_idempotency_key"),
    )

    # BIGINT on PostgreSQL for high-volume; Integer on SQLite for compatibility.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )

    # --- Idempotency ----------------------------------------------------------

    # Caller-supplied idempotency key.  Convention:  "order:{order_id}:jit_funding"
    # The UNIQUE constraint is the DB-level idempotency guarantee.
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)

    # --- Association ----------------------------------------------------------

    # Stores the internal_order_id string (not FK to orders.id, to avoid
    # coupling the reservation ledger to the order lifecycle during Phase 2).
    # Phase 6 may add the FK once the full lifecycle is wired.
    order_id: Mapped[str] = mapped_column(String(40), nullable=False, index=False)

    # Provider whose Binance UID will receive the payout (Phase 6).
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_providers.id", ondelete="RESTRICT"), nullable=False
    )

    # The specific product being purchased.
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )

    # --- Financial -----------------------------------------------------------

    # Amount reserved from the shared Binance USDT pool.
    # NUMERIC(18, 8) — 8 decimal places matches USDT precision.
    amount_usdt: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)

    # Currency of this reservation.  Phase 1–6: USDT only.
    currency: Mapped[str] = mapped_column(
        String(10), nullable=False, default="USDT", server_default="USDT"
    )

    # Funding mode that created this reservation.  Always BINANCE_JIT in Phase 2.
    funding_mode: Mapped[str] = mapped_column(
        String(30), nullable=False, default="BINANCE_JIT", server_default="BINANCE_JIT"
    )

    # --- Status ---------------------------------------------------------------

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=ReservationStatus.PENDING, server_default="PENDING"
    )

    # --- Timestamps and TTL --------------------------------------------------

    # --- Phase 5: Payout lifecycle lock --------------------------------------

    # When True, this reservation is owned by an active BinancePayoutAttempt.
    # TTL expiry is suspended: expire_stale_reservations() must NOT sweep this row.
    # The accounting query must include this row regardless of expires_at.
    # Set to True inside the write-ahead transaction BEFORE the Binance API call.
    # Never reset to False by payout code — terminal state is set by confirm/release.
    payout_locked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )

    # Agreed TTL: 20 minutes.  The accounting query also excludes past expires_at,
    # so even if the status is not yet updated to EXPIRED, capacity is freed.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    # --- Lifecycle timestamps ------------------------------------------------

    # Set when a Binance payout succeeds (Phase 6).
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set when the reservation is explicitly released.
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Human-readable reason for release or expiry.
    release_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # --- Relationships -------------------------------------------------------

    provider: Mapped["Provider"] = relationship()
    product: Mapped["Product"] = relationship()


# ---------------------------------------------------------------------------
# Phase 4 — Binance Balance Snapshot (audit/cache record)
# ---------------------------------------------------------------------------


class BinanceBalanceSnapshot(Base):
    """Persistent audit record of a Binance Pay balance query.

    Phase 4 — created after every Binance API call (success or failure).

    Design invariants:
      - This is an AUDIT/CACHE record, NOT the authoritative freshness source.
        Freshness is determined by the in-memory BinanceBalanceService cache.
      - balance_usdt is NULL on API failure (is_trusted=False).
      - error_message is SANITIZED — never contains API keys, signatures,
        or authentication headers.
      - The global Binance USDT pool is shared across all providers.
        There are no provider-specific columns here.
      - No financial reservation is created by storing this record.

    Relationship to financial capacity:
      The BinanceBalanceService uses the most-recent trusted snapshot (via
      the in-memory cache) combined with the active reservation sum and the
      configured safety reserve to compute the available JIT financial capital.

      Available capital = balance_usdt - active_reservations - safety_reserve
    """

    __tablename__ = "binance_balance_snapshots"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )

    # Wallet type queried (e.g. "FUNDING_WALLET")
    wallet_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="FUNDING_WALLET",
        server_default="FUNDING_WALLET",
    )

    # Currency queried and validated (e.g. "USDT")
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="USDT",
        server_default="USDT",
    )

    # Verified balance in the configured currency.
    # NULL when the API call failed (is_trusted=False).
    # NEVER float — NUMERIC(18,8) for full USDT precision.
    balance_usdt: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 8, asdecimal=True),
        nullable=True,
    )

    # Timestamp of the successful Binance API verification.
    # NULL when the API call failed.
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # True if the Binance API call succeeded and the balance is verified.
    # False on any API error (auth, timeout, rate limit, malformed response).
    is_trusted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )

    # Sanitized error code (e.g. "400002", "TIMEOUT", "429") on failure.
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Sanitized error message. MUST NOT contain credentials or signatures.
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Record creation timestamp
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )


# ---------------------------------------------------------------------------
# Phase 5 — Binance Payout Attempt (write-ahead financial ledger)
# ---------------------------------------------------------------------------


class BinancePayoutAttempt(Base):
    """Write-ahead ledger for a single Binance Pay payout attempt.

    Phase 5 — created BEFORE the Binance API call is made (write-ahead safety).
    One row per payout batch.  Rows are immutable audit records after reaching
    a terminal state (SUCCESS or FAILED).

    ## State machine (system_status)

        PENDING              → Committed to DB; Binance call imminent or in-flight.
        UNKNOWN              → Non-definitive response; reconciliation will query.
        PART_SUCCESS         → batchStatus=PART_SUCCESS from query; inspecting items.
        MANUAL_REVIEW_REQUIRED → Admin action required (max queries reached, CANCELED, REFUNDED).
        SUCCESS              → Terminal: payout confirmed; reservation CONFIRMED.
        FAILED               → Terminal: payout definitively failed; reservation RELEASED.

    ## Binance idempotency

        request_id and merchant_send_id are generated ONCE at creation.
        They are NEVER reused — not even on retry.  A new payout attempt
        uses a completely new row with new IDs.

    ## Double-payout prevention

        DB:  UNIQUE(request_id), UNIQUE(merchant_send_id)
             Partial UNIQUE(order_id) WHERE non-terminal (PostgreSQL only)
        App: SELECT Order FOR UPDATE + SELECT Reservation FOR UPDATE
             + active attempt check inside write-ahead transaction.
        Binance: requestId idempotency (same requestId = same result, no double debit).

        The COMBINATION of all three layers prevents double financial execution.

    ## Security

        - recipient_uid is an immutable snapshot of Provider.binance_uid at creation.
        - error_message must never contain API keys, secrets, or signatures.
        - REFUNDED item status → MANUAL_REVIEW_REQUIRED (never auto-release).
        - CANCELED batch status → MANUAL_REVIEW_REQUIRED (never auto-release).
    """

    __tablename__ = "binance_payout_attempts"

    __table_args__ = (
        Index("ix_payout_attempts_order_id",         "order_id"),
        Index("ix_payout_attempts_status_created",   "system_status", "created_at"),
        Index("ix_payout_attempts_reservation_id",   "reservation_id"),
        Index("ix_payout_attempts_provider_id",      "provider_id"),
        Index("ix_payout_attempts_binance_order_id", "binance_order_id"),
    )

    # Primary key: BIGINT on PostgreSQL, Integer on SQLite
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )

    # ---- Association --------------------------------------------------------

    # internal_order_id string (not FK to orders.id — see design comments)
    order_id: Mapped[str] = mapped_column(String(40), nullable=False)

    # FK to financial_reservations.id — RESTRICT prevents deletion of reserved rows
    reservation_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("financial_reservations.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # FK to supplier_providers.id
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_providers.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # ---- Immutable payout parameters ----------------------------------------

    # Snapshot of Provider.binance_uid at creation time. Immutable audit record.
    # If admin later changes Provider.binance_uid, this row retains the original.
    recipient_uid: Mapped[str] = mapped_column(String(50), nullable=False)

    # Always "BINANCE_ID" for UID-based transfers
    receive_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="BINANCE_ID", server_default="BINANCE_ID"
    )

    # Always "FUNDING_WALLET" — required field per Binance Pay API
    transfer_method: Mapped[str] = mapped_column(
        String(30), nullable=False, default="FUNDING_WALLET", server_default="FUNDING_WALLET"
    )

    # Always "USDT" in Phase 5
    currency: Mapped[str] = mapped_column(
        String(10), nullable=False, default="USDT", server_default="USDT"
    )

    # ---- Financial amounts --------------------------------------------------

    # Amount to transfer to the provider (supplier cost × quantity)
    transfer_amount_usdt: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)

    # Configured fee buffer reserved on top of transfer amount
    fee_buffer_usdt: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0"), server_default="0"
    )

    # Total reserved from the Binance pool: transfer_amount + fee_buffer
    reservation_amount_usdt: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)

    # Fee estimate at creation time (= fee_buffer_usdt)
    fee_estimate_usdt: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0"), server_default="0"
    )

    # Actual payout fee from Binance query response (payoutFee field); NULL until confirmed
    actual_fee_usdt: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)

    # Total actually debited: transfer_amount + actual_fee_usdt; NULL until confirmed
    total_debited_usdt: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)

    # ---- Binance idempotency keys -------------------------------------------

    # Batch idempotency key: secrets.token_hex(16) = 32 hex chars, no hyphens
    # UNIQUE constraint enforced at DB level
    request_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)

    # Item idempotency key: secrets.token_hex(16) = 32 hex chars, no hyphens
    # UNIQUE constraint enforced at DB level
    merchant_send_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)

    # ≤32 chars: "SZ-{internal_order_id}"[:32]
    batch_name: Mapped[str] = mapped_column(String(32), nullable=False)

    # ≤128 chars: "JIT order {internal_order_id}"[:128]
    remark: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # ---- State machine ------------------------------------------------------

    # Internal system status. Valid values: PENDING, UNKNOWN, PART_SUCCESS,
    # MANUAL_REVIEW_REQUIRED, SUCCESS, FAILED.
    # Terminal states: SUCCESS, FAILED.
    # Raw Binance CANCELED is normalized to MANUAL_REVIEW_REQUIRED.
    system_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="PENDING", server_default="PENDING"
    )

    # Raw Binance batchStatus from the most recent query (for audit/diagnostics)
    binance_batch_status: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # Raw Binance item-level status from the most recent query
    binance_item_status: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # ---- Lifecycle timestamps -----------------------------------------------

    # Set to utc_now() just before the Binance initiate_payout() call
    initiated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set when ACCEPTED response observed
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set when SUCCESS confirmed (via query response)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set when FAILED confirmed
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Timestamp of most recent payout/query call
    last_queried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Count of payout/query calls made for this attempt (reconciliation counter)
    query_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    # ---- Error diagnostics --------------------------------------------------

    # Sanitized Binance error code (e.g. "400002").
    # MUST NOT contain credentials, signatures, or auth headers.
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Sanitized error message.
    # MUST NOT contain credentials, signatures, or auth headers.
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # ---- Actual Binance Provider Transaction ID (Phase 2) -------------------
    # Actual Order ID returned in Binance Pay response (orderId / transferId).
    # NULL until confirmed by Binance. Never locally generated or fabricated.
    binance_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # ---- ProdSeller Telegram Deposit Handoff Fields (Phase 2) ----------------
    # True only after the actual binance_order_id has been transmitted to ProdSeller bot
    prodseller_order_id_submitted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    prodseller_order_id_submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # True when ProdSeller bot reports "Deposit Approved!"
    prodseller_deposit_approved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    prodseller_deposit_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Amount credited as reported by ProdSeller Telegram bot message
    prodseller_credited_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 8), nullable=True
    )

    # New provider balance as reported by ProdSeller Telegram bot message
    prodseller_reported_balance: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 8), nullable=True
    )

    # Provider balance verified independently via ProdSeller REST API (/v1/balance)
    prodseller_rest_verified_balance: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 8), nullable=True
    )
    prodseller_balance_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ---- Admin resolution fields -------------------------------------------

    # Admin identifier who resolved this attempt (email or username)
    admin_resolved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Timestamp of admin resolution
    admin_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Admin decision rationale (for audit trail)
    admin_resolution_note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # ---- Standard timestamps ------------------------------------------------

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    # ---- Relationships ------------------------------------------------------

    reservation: Mapped["FinancialReservation"] = relationship()
    provider:    Mapped["Provider"]             = relationship()

