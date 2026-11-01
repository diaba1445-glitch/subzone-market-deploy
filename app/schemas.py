from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProductPriceUpdate(BaseModel):
    price: Decimal = Field(gt=0)


class ProductActiveUpdate(BaseModel):
    is_active: bool


class ProductAdminUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category_id: int | None = None
    price: Decimal | None = Field(default=None, gt=0)
    markup_type: str | None = None
    markup_value: Decimal | None = Field(default=None, ge=0)
    payment_fee_percent: Decimal | None = Field(default=None, ge=0)
    risk_reserve: Decimal | None = Field(default=None, ge=0)
    minimum_profit: Decimal | None = Field(default=None, ge=0)


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_product_id: str
    name: str
    custom_name: str | None = None
    display_name: str | None = None
    description: str | None
    category_id: int | None
    customer_price: Decimal
    original_price: Decimal | None = None
    currency: str
    availability: bool
    duration: str | None
    delivery_type: str | None
    purchase_mode: str = "DIRECT"
    support_purchase_status: str = "AVAILABLE"
    fulfillment_source: str = "SUPPLIER"
    own_stock_delivery_template: str | None = None
    is_active: bool
    last_synced_at: datetime | None


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_order_id: str
    user_id: int
    product_id: int
    quantity: int
    status: str
    customer_amount: Decimal
    currency: str
    created_at: datetime
    updated_at: datetime
    failure_reason: str | None


class CatalogChangeActionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    note: str | None = None
    customer_price: Decimal | None = Field(default=None, gt=0)
    custom_name: str | None = None
    name: str | None = None
    category_id: int | None = None
    store_visible: bool | None = None
    description: str | None = None
    duration: str | None = None
    delivery_type: str | None = None


class CatalogChangeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_id: int
    provider_name: str | None = None
    product_id: int | None = None
    product_name: str | None = None
    supplier_product_id: str
    change_type: str
    status: str
    current_data: dict
    proposed_data: dict
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None = None
    reviewed_by: int | None = None
    review_note: str | None = None
    applied_overrides: dict | None = None


class CatalogApprovalsCountResponse(BaseModel):
    pending_count: int


class CatalogChangeBatchApproveRequest(BaseModel):
    change_ids: list[int] = Field(min_length=1)
    note: str | None = None


class AdminProviderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    is_active: bool
    product_count: int = 0
    pending_changes_count: int = 0


class AdminProviderWallet(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider_id: int
    slug: str
    name: str
    is_active: bool
    configured: bool
    status: str  # "ok" | "error" | "unconfigured"
    balance: Decimal | None = None
    currency: str | None = None
    balance_egp: Decimal | None = None
    rate_to_egp: Decimal | None = None
    error_message: str | None = None
    updated_at: datetime


class AdminProviderWalletsResponse(BaseModel):
    wallets: list[AdminProviderWallet]
    updated_at: datetime



# ---------------------------------------------------------------------------
# Admin Auth & Dashboard Schemas (Phase 1)
# ---------------------------------------------------------------------------


class AdminLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class AdminUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None = None
    role: str
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


class AdminLogoutResponse(BaseModel):
    status: str = "ok"
    message: str = "Successfully logged out"


class CSRFTokenResponse(BaseModel):
    csrf_token: str


class TelegramTicketCreateRequest(BaseModel):
    telegram_user_id: int


class TelegramTicketCreateResponse(BaseModel):
    ticket: str
    expires_at: datetime
    expires_in_seconds: int
    dashboard_login_url: str


class TelegramTicketExchangeRequest(BaseModel):
    ticket: str = Field(min_length=1)



# ---------------------------------------------------------------------------
# Admin Products Schemas (Phase 2A)
# ---------------------------------------------------------------------------


class AdminProductListItem(BaseModel):
    """Lightweight product record for paginated listing."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_id: int
    supplier_product_id: str
    name: str
    custom_name: str | None = None
    display_name: str | None = None
    description: str | None = None
    category_id: int | None = None
    supplier_cost: Decimal
    customer_price: Decimal
    suggested_price: Decimal | None = None
    customer_price_override_egp: Decimal | None = None
    currency: str
    availability: bool
    stock: int | None = None
    provider_stock: int | None = None
    balance_capacity: int | None = None
    purchasable_quantity: int | None = None
    is_purchasable: bool | None = None
    store_visible: bool
    display_order: int
    is_active: bool
    is_master: bool = False
    routing_sources_count: int = 0
    master_product_id: int | None = None
    master_product_name: str | None = None
    duration: str | None = None
    delivery_type: str | None = None
    purchase_mode: str = "DIRECT"
    support_purchase_status: str = "AVAILABLE"
    fulfillment_source: str = "SUPPLIER"
    own_stock_delivery_template: str | None = None
    broadcast_image_url: str | None = None
    is_featured: bool = False
    stock_override: int | None = None
    original_price: Decimal | None = None
    pending_approvals_count: int = 0
    pending_change_types: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AdminProductListResponse(BaseModel):
    """Paginated product list response."""
    items: list[AdminProductListItem]
    total: int
    page: int
    page_size: int
    pages: int
    available_count: int = 0
    out_of_stock_count: int = 0
    balance_purchasable_count: int = 0
    featured_count: int = 0
    pending_approvals_count: int = 0
    provider_balances: dict[str, str] = Field(default_factory=dict)


class AdminProductDetailResponse(AdminProductListItem):
    """Full product detail including pricing breakdown for admin."""
    pricing_breakdown: dict | None = None
    last_synced_at: datetime | None = None
    product_metadata: dict | None = None
    pending_changes: list[CatalogChangeResponse] = Field(default_factory=list)


class AdminProductCreateRequest(BaseModel):
    """Request body for creating a new product directly (manual/custom offerings)."""
    name: str = Field(min_length=1, max_length=255)
    supplier_cost: Decimal = Field(ge=0)
    customer_price: Decimal = Field(gt=0)
    custom_name: str | None = Field(default=None, max_length=255)
    description: str | None = None
    category_id: int | None = None
    provider_id: int | None = None
    supplier_product_id: str | None = Field(default=None, max_length=255)
    currency: str = Field(default="EGP", max_length=3)
    store_visible: bool = True
    is_active: bool = True
    duration: str | None = Field(default=None, max_length=120)
    delivery_type: str | None = Field(default=None, max_length=120)
    purchase_mode: str = Field(default="DIRECT", pattern="^(DIRECT|SUPPORT_ASSISTED)$")
    support_purchase_status: str = Field(default="AVAILABLE", pattern="^(AVAILABLE|SOLD_OUT)$")
    fulfillment_source: str = Field(default="SUPPLIER", pattern="^(SUPPLIER|OWN_STOCK)$")
    own_stock_delivery_template: str | None = Field(default=None, max_length=4000)
    broadcast_image_url: str | None = Field(default=None, max_length=500)
    is_featured: bool = False
    stock_override: int | None = None
    original_price: Decimal | None = None


class AdminProductUpdateRequest(BaseModel):
    """Partial update request for non-price product fields.

    Price overrides must go through PATCH /admin/pricing/products/{id}.
    """
    custom_name: str | None = Field(default=None, max_length=255)
    reset_custom_name: bool = False
    description: str | None = None
    category_id: int | None = None
    store_visible: bool | None = None
    is_active: bool | None = None
    display_order: int | None = None
    purchase_mode: str | None = Field(default=None, pattern="^(DIRECT|SUPPORT_ASSISTED)$")
    support_purchase_status: str | None = Field(default=None, pattern="^(AVAILABLE|SOLD_OUT)$")
    fulfillment_source: str | None = Field(default=None, pattern="^(SUPPLIER|OWN_STOCK)$")
    own_stock_delivery_template: str | None = Field(default=None, max_length=4000)
    broadcast_image_url: str | None = Field(default=None, max_length=500)
    is_featured: bool | None = None
    stock_override: int | None = None
    original_price: Decimal | None = None
    clear_original_price: bool = False



class AdminProductReorderItem(BaseModel):
    id: int
    display_order: int = Field(ge=0)


class AdminProductBatchReorderRequest(BaseModel):
    items: list[AdminProductReorderItem] = Field(min_length=1)


class AdminProductSingleReorderRequest(BaseModel):
    new_position: int = Field(ge=1)
    provider_id: int | None = None


# ---------------------------------------------------------------------------
# Admin Categories Schemas (Phase 2A)
# ---------------------------------------------------------------------------


class AdminCategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    is_active: bool
    products_count: int = 0
    created_at: datetime
    updated_at: datetime


class AdminCategoryCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, max_length=120)
    is_active: bool = True


class AdminCategoryUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=120)
    is_active: bool | None = None


# ---------------------------------------------------------------------------
# Admin Pricing Schemas (Phase 2A)
# ---------------------------------------------------------------------------


class AdminPricingSettingsResponse(BaseModel):
    """Current effective global pricing settings."""
    default_markup_percent: Decimal
    min_profit_egp: Decimal
    estimated_gateway_fee_percent: Decimal
    risk_reserve_egp: Decimal
    source: str  # "database" | "env_defaults"
    updated_at: datetime | None = None
    updated_by: str | None = None
    manual_usd_to_egp_rate: Decimal | None = None
    live_usd_to_egp_rate: Decimal | None = None
    rate_mode: str = "MANUAL"
    admin_spread_egp: Decimal = Decimal("0.00")
    effective_usd_to_egp_rate: Decimal | None = None
    live_rate_updated_at: datetime | None = None
    live_rate_source: str | None = None
    cryptobot_enabled: bool = False
    cryptobot_configured: bool = False
    cryptobot_network: str = "mainnet"
    sha7nawy_enabled: bool = True
    sha7nawy_configured: bool = False
    sha7nawy_active: bool = False
    cryptobot_active: bool = False
    cryptobot_master_enabled: bool = True


class AdminPaymentMethodsSettingsResponse(BaseModel):
    sha7nawy_enabled: bool
    sha7nawy_configured: bool
    sha7nawy_active: bool
    cryptobot_enabled: bool
    cryptobot_configured: bool
    cryptobot_active: bool
    cryptobot_master_enabled: bool
    cryptobot_network: str
    updated_at: datetime | None = None
    updated_by: str | None = None


class AdminPaymentMethodsSettingsUpdateRequest(BaseModel):
    sha7nawy_enabled: bool | None = None
    cryptobot_enabled: bool | None = None


class AdminPricingSettingsUpdateRequest(BaseModel):
    """Update one or more global pricing settings (all fields optional)."""
    markup_percent: Decimal | None = Field(default=None, ge=0, le=999)
    min_profit_egp: Decimal | None = Field(default=None, ge=0)
    gateway_fee_percent: Decimal | None = Field(default=None, ge=0, le=Decimal("99.99"))
    risk_reserve_egp: Decimal | None = Field(default=None, ge=0)
    manual_usd_to_egp_rate: Decimal | None = Field(default=None, gt=0)
    rate_mode: str | None = Field(default=None)
    admin_spread_egp: Decimal | None = Field(default=None)


class AdminProductPriceBreakdownResponse(BaseModel):
    """Detailed pricing breakdown for a single product (admin-only)."""
    product_id: int
    product_name: str
    supplier_cost_egp: Decimal
    suggested_price_egp: Decimal | None = None
    override_price_egp: Decimal | None = None
    final_customer_price_egp: Decimal
    estimated_gateway_fee_egp: Decimal
    gateway_fee_type: str
    risk_reserve_egp: Decimal
    expected_profit_egp: Decimal
    profit_margin_pct: Decimal
    min_profit_required_egp: Decimal
    is_profitable: bool
    override_active: bool
    store_visible: bool
    supplier_available: bool
    manual_usdt_price: Decimal | None = None


class AdminProductPriceOverrideRequest(BaseModel):
    """Set or clear a price override for a product.

    - Set override_price_egp > 0 to apply a manual price.
    - Set override_price_egp to null to clear the override and revert to suggested price.
    """
    override_price_egp: Decimal | None = Field(default=None, gt=0)
    manual_usdt_price: Decimal | None = Field(default=None, gt=0)
    clear_manual_usdt_price: bool = False


# ---------------------------------------------------------------------------
# Provider Funding Architecture Schemas (Phase 1)
# ---------------------------------------------------------------------------


class ProviderFundingSettingsResponse(BaseModel):
    """Current effective global provider funding configuration."""

    funding_mode: str
    """Active funding mode: 'PROVIDER_WALLET' or 'BINANCE_JIT'."""

    binance_safety_reserve_usdt: Decimal
    """Minimum USDT balance that must remain available above active reservations."""

    source: str
    """Where the settings were read from: 'database' or 'env_defaults'."""

    binance_is_configured: bool
    """True if Binance Pay API credentials (key + secret) are present in settings."""

    binance_jit_supported_slugs: list[str]
    """Provider slugs that support BINANCE_JIT funding mode."""

    updated_at: datetime | None = None
    updated_by: str | None = None


class ProviderFundingModeUpdate(BaseModel):
    """Request body to update the global provider funding mode."""

    funding_mode: str = Field(
        description="Must be 'PROVIDER_WALLET' or 'BINANCE_JIT'.",
    )
    binance_safety_reserve_usdt: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=(
            "Optional: update the minimum USDT safety reserve. "
            "If omitted, the existing value is retained."
        ),
    )


class ProviderBinanceUidUpdate(BaseModel):
    """Request body to set or clear a provider's Binance UID.

    Used by the admin dashboard to configure which Binance account
    receives JIT payout transfers for each provider.
    """

    binance_uid: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Binance Pay UID of the provider's receiving account. "
            "Set to null or empty string to clear the UID and disable "
            "BINANCE_JIT funding for this provider."
        ),
    )


class ProviderFundingStatusItem(BaseModel):
    """JIT funding readiness summary for a single provider."""

    provider_id: int
    slug: str
    name: str
    is_active: bool
    supports_binance_jit: bool
    """True if this provider's slug is in BINANCE_JIT_SUPPORTED_SLUGS."""

    binance_uid_configured: bool
    """True if Provider.binance_uid is non-empty."""

    binance_uid_hint: str | None = None
    """Partial hint of the configured UID (first 4 + last 4 chars), or None."""

    jit_ready: bool
    """True if supports_binance_jit AND binance_uid_configured AND global mode is BINANCE_JIT."""

    unavailable_reason: str | None = None
    """Human-readable explanation when jit_ready=False."""


class ProviderFundingStatusResponse(BaseModel):
    """Funding readiness summary for all active providers."""

    global_funding_mode: str
    binance_is_configured: bool
    providers: list[ProviderFundingStatusItem]
    updated_at: datetime


class ProdSellerLiveFundingTestRequest(BaseModel):
    """Admin request to execute a controlled live funding test for ProdSeller."""

    amount_usdt: Decimal = Field(
        ...,
        description="Amount in USDT to fund ProdSeller (must be >= 0.10 and <= PRODSELLER_LIVE_TEST_MAX_USDT)",
    )
    confirmation: str = Field(
        ...,
        description="Explicit human confirmation string; must exactly equal 'FUND_PRODSELLER'",
    )
    dry_run: bool = Field(
        default=False,
        description="If True, performs preflight and simulates the flow without moving real funds.",
    )


class ProdSellerLiveFundingTestResponse(BaseModel):
    """Admin response summary for a controlled live funding test."""

    funding_reference: str
    status: str
    provider: str
    amount_usdt: Decimal
    dynamic_uid_masked: str | None = None
    payout_attempt_id: int | None = None
    binance_order_id_masked: str | None = None
    prodseller_telegram_submitted: bool = False
    prodseller_deposit_approved: bool = False
    credited_amount: Decimal | None = None
    reported_balance: Decimal | None = None
    rest_verified_balance: Decimal | None = None
    balance_verification: str
    error_message: str | None = None
    is_dry_run: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Product Grouping & Waterfall Routing Admin Schemas (Phase 3)
# ---------------------------------------------------------------------------


class AdminProductMergeChildItem(BaseModel):
    child_product_id: int = Field(gt=0, description="ID of the child product to group")
    priority: int | None = Field(default=None, ge=1, description="Optional explicit priority (1-based)")
    is_enabled: bool = Field(default=True, description="Whether this routing rule is initially enabled")


class AdminProductMergeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255, description="Master product title")
    customer_price: Decimal = Field(gt=0, description="Customer-facing retail price for the Master Product")
    description: str | None = Field(default=None, description="Master product description")
    category_id: int | None = Field(default=None, description="Category ID")
    broadcast_image_url: str | None = Field(default=None, max_length=500, description="Image / cover URL")
    children: list[AdminProductMergeChildItem] | None = Field(default=None, description="Detailed list of child products with priority")
    child_product_ids: list[int] | None = Field(default=None, description="Convenience list of child IDs (ordered by priority)")


class AdminChildRoutingItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    child_product_id: int
    name: str
    custom_name: str | None = None
    provider_id: int
    provider_name: str
    provider_slug: str
    priority: int
    is_enabled: bool
    is_active: bool
    availability: bool
    effective_capacity: int
    supplier_cost: Decimal
    calculated_profit: Decimal
    is_profitable: bool
    payment_fee: Decimal = Decimal("0.00")
    risk_reserve: Decimal = Decimal("0.00")
    minimum_required_profit: Decimal = Decimal("0.00")
    route_status: str = "ELIGIBLE"
    status_reason: str | None = None
    delivery_type: str | None = None
    duration: str | None = None
    region: str | None = None
    compatibility: dict[str, Any] = Field(default_factory=dict)


class AdminMasterHealthSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    master_id: int
    master_name: str
    customer_price: Decimal
    aggregate_capacity: int
    enabled_routes: int
    eligible_routes: int
    unprofitable_routes: int
    unavailable_routes: int
    disabled_routes: int


class AdminRouteHealthDiagnosticResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    master_product_id: int
    master_name: str
    child_product_id: int
    child_name: str
    priority: int
    is_enabled: bool
    provider_id: int
    provider_name: str
    provider_active: bool
    child_active: bool
    availability: bool
    capacity: int
    supplier_cost: Decimal
    customer_price: Decimal
    payment_fee: Decimal
    risk_reserve: Decimal
    minimum_required_profit: Decimal
    projected_profit: Decimal
    is_profitable: bool
    route_status: str
    status_reason: str | None = None


class AdminCapacityHealthItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    master_id: int
    master_name: str
    advertised_capacity: int
    sum_eligible_children_capacity: int
    has_mismatch: bool
    mismatch_type: str | None = None
    details: str | None = None


class AdminProviderHealthItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider_id: int
    provider_name: str
    provider_slug: str
    provider_active: bool
    availability: bool
    recent_successes: int = 0
    recent_failed_attempts: int = 0
    recent_unknown_attempts: int = 0


class AdminFulfillmentReviewItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    allocation_id: int
    order_id: int
    internal_order_id: str
    master_product_id: int | None = None
    child_product_id: int
    child_name: str
    provider_id: int
    provider_name: str
    supplier_order_id: str | None = None
    allocation_status: str
    failure_reason: str | None = None
    created_at: datetime


class AdminSuspiciousFulfillmentItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_id: int
    internal_order_id: str
    issue_type: str
    requested_quantity: int
    fulfilled_quantity: int
    allocations_count: int
    details: str
    allocations: list[dict[str, Any]] = Field(default_factory=list)


class AdminGroupingDiagnosticsOverviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    timestamp: datetime
    active_masters_count: int
    master_summaries: list[AdminMasterHealthSummaryResponse] = Field(default_factory=list)
    route_diagnostics: list[AdminRouteHealthDiagnosticResponse] = Field(default_factory=list)
    capacity_health: list[AdminCapacityHealthItemResponse] = Field(default_factory=list)
    provider_health: list[AdminProviderHealthItemResponse] = Field(default_factory=list)
    fulfillment_review_queue: list[AdminFulfillmentReviewItemResponse] = Field(default_factory=list)
    suspicious_fulfillments: list[AdminSuspiciousFulfillmentItemResponse] = Field(default_factory=list)


class AdminProductRoutingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    master_product_id: int
    name: str
    customer_price: Decimal
    currency: str = "EGP"
    is_master: bool
    store_visible: bool
    is_active: bool
    availability: bool
    category_id: int | None = None
    broadcast_image_url: str | None = None
    aggregate_capacity: int
    delivery_type: str | None = None
    children: list[AdminChildRoutingItemResponse] = Field(default_factory=list)
    health_summary: AdminMasterHealthSummaryResponse | None = None
    capacity_mismatch: bool = False


class AdminRoutingRuleUpdateItem(BaseModel):
    child_product_id: int = Field(gt=0)
    priority: int = Field(ge=1)
    is_enabled: bool = True


class AdminProductRoutingUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    customer_price: Decimal | None = Field(default=None, gt=0)
    description: str | None = None
    category_id: int | None = None
    broadcast_image_url: str | None = Field(default=None, max_length=500)
    rules: list[AdminRoutingRuleUpdateItem] = Field(min_length=1, description="Updated routing rules with normalized priorities")


class AdminProductUnmergeResponse(BaseModel):
    master_product_id: int
    status: str
    restored_children_count: int
    restored_child_ids: list[int]
    message: str




