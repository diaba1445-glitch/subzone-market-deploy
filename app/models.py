from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base
from .state_machine import (
    CampaignEntryStatus,
    CampaignRuleType,
    CampaignStatus,
    GiveawayStatus,
    PrizeType,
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

    orders: Mapped[list["Order"]] = relationship(back_populates="user")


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
    """

    __tablename__ = "supplier_providers"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="provider")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        # Composite UNIQUE: each provider can have its own product with the same
        # external ID. Products from different providers are independent records.
        UniqueConstraint("provider_id", "supplier_product_id", name="uq_products_provider_supplier"),
        Index("ix_products_active_category", "is_active", "category_id"),
        Index("ix_products_display_order", "display_order", "id"),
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
    product_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    provider: Mapped["Provider"] = relationship(back_populates="products")
    category: Mapped[Category | None] = relationship(back_populates="products")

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
        """Fixed broadcast image URL stored in product_metadata, with image_url fallback."""
        meta = self.product_metadata or {}
        return meta.get("broadcast_image_url") or meta.get("image_url") or meta.get("banner_url")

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
    wallet_number_last4: Mapped[str] = mapped_column(String(4), nullable=False)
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

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    # Telegram user ID of the admin who made the last change, stored as a string.
    # Never store credentials or sensitive identifiers here.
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
    tier1_reward_mode: Mapped[str] = mapped_column(String(20), default="LUCKY_BOX", server_default="LUCKY_BOX", nullable=False)  # "GIVEAWAY" or "LUCKY_BOX"
    tier1_giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"), nullable=True)
    tier1_reward_friend: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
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
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    referee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)  # PENDING, CONVERTED, REJECTED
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
    revealed_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)  # Revealed secret post-draw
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





