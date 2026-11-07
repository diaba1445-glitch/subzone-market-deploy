// ============================================================================
// Subzone Admin Dashboard Domain Models
// Explicitly aligned with FastAPI Backend OpenAPI schemas (/api/v1/admin/*)
// ============================================================================

export interface AdminUser {
  id: number;
  username: string;
  email: string;
  role: string;
  is_active: boolean;
}

export interface CSRFTokenResponse {
  csrf_token: string;
}

// ----------------------------------------------------------------------------
// Products & Categories
// ----------------------------------------------------------------------------

export interface Category {
  id: number;
  name: string;
  slug: string;
  is_active: boolean;
  products_count: number;
  created_at?: string;
  updated_at?: string;
}

export interface AdminProductListItem {
  id: number;
  name: string;
  custom_name?: string | null;
  supplier_product_id: string;
  provider_id: number;
  provider_name?: string;
  category_id: number | null;
  category_name?: string | null;
  duration?: string | null;
  delivery_type?: string | null;
  purchase_mode?: "DIRECT" | "SUPPORT_ASSISTED" | string;
  support_purchase_status?: "AVAILABLE" | "SOLD_OUT" | string;
  fulfillment_source?: "SUPPLIER" | "OWN_STOCK" | string;
  own_stock_delivery_template?: string | null;
  customer_price: string;
  supplier_cost: string;
  currency: string;
  availability: boolean;
  stock?: number | null;
  provider_stock?: number | null;
  balance_capacity?: number | null;
  purchasable_quantity?: number | null;
  is_purchasable?: boolean | null;
  store_visible: boolean;
  display_order: number;
  is_active: boolean;
  is_master?: boolean;
  routing_sources_count?: number;
  master_product_id?: number | null;
  master_product_name?: string | null;
  has_price_override?: boolean;
  broadcast_image_url?: string | null;
  is_featured?: boolean;
  stock_override?: number | null;
  original_price?: string | null;
  pending_approvals_count?: number;
  pending_change_types?: string[];
}

export interface AdminProductDetail {
  id: number;
  name: string;
  custom_name?: string | null;
  supplier_product_id: string;
  provider_id: number;
  category_id: number | null;
  customer_price: string;
  suggested_price?: string;
  supplier_cost: string;
  currency: string;
  availability: boolean;
  provider_stock?: number | null;
  store_visible: boolean;
  display_order: number;
  is_active: boolean;
  is_master?: boolean;
  routing_sources_count?: number;
  master_product_id?: number | null;
  master_product_name?: string | null;
  description: string | null;
  duration?: string | null;
  delivery_type?: string | null;
  purchase_mode?: "DIRECT" | "SUPPORT_ASSISTED" | string;
  support_purchase_status?: "AVAILABLE" | "SOLD_OUT" | string;
  fulfillment_source?: "SUPPLIER" | "OWN_STOCK" | string;
  own_stock_delivery_template?: string | null;
  broadcast_image_url?: string | null;
  is_featured?: boolean;
  stock_override?: number | null;
  original_price?: string | null;
  product_metadata: Record<string, unknown>;
  pricing_breakdown?: ProductPriceBreakdown | null;
  pending_approvals_count?: number;
  pending_changes?: CatalogChange[];
  created_at?: string;
  updated_at?: string;
}

// ----------------------------------------------------------------------------
// Product Grouping & Waterfall Routing (Phase 4)
// ----------------------------------------------------------------------------

export interface MasterHealthSummary {
  master_id: number;
  master_name: string;
  customer_price: string;
  aggregate_capacity: number;
  enabled_routes: number;
  eligible_routes: number;
  unprofitable_routes: number;
  unavailable_routes: number;
  disabled_routes: number;
}

export interface ChildRoutingItem {
  child_product_id: number;
  name: string;
  custom_name?: string | null;
  provider_id: number;
  provider_name: string;
  provider_slug: string;
  priority: number;
  is_enabled: boolean;
  is_active: boolean;
  availability: boolean;
  effective_capacity: number;
  supplier_cost: string;
  calculated_profit: string;
  is_profitable: boolean;
  payment_fee?: string;
  risk_reserve?: string;
  minimum_required_profit?: string;
  route_status?: "ELIGIBLE" | "DISABLED" | "INACTIVE_CHILD" | "UNAVAILABLE" | "INACTIVE_PROVIDER" | "UNPROFITABLE" | "INCOMPATIBLE" | string;
  status_reason?: string | null;
  delivery_type?: string | null;
  duration?: string | null;
  region?: string | null;
  compatibility?: Record<string, any>;
}

export interface ProductRoutingDetail {
  master_product_id: number;
  name: string;
  customer_price: string;
  currency: string;
  is_master: boolean;
  store_visible: boolean;
  is_active: boolean;
  availability: boolean;
  category_id?: number | null;
  broadcast_image_url?: string | null;
  aggregate_capacity: number;
  delivery_type?: string | null;
  children: ChildRoutingItem[];
  health_summary?: MasterHealthSummary | null;
  capacity_mismatch?: boolean;
}

export interface MergeChildItemPayload {
  child_product_id: number;
  priority?: number | null;
  is_enabled?: boolean;
}

export interface MergeProductsPayload {
  name: string;
  customer_price: string | number;
  description?: string | null;
  category_id?: number | null;
  broadcast_image_url?: string | null;
  children?: MergeChildItemPayload[];
  child_product_ids?: number[];
}

export interface UpdateRoutingRuleItemPayload {
  child_product_id: number;
  priority: number;
  is_enabled: boolean;
}

export interface UpdateProductRoutingPayload {
  name?: string | null;
  customer_price?: string | number | null;
  description?: string | null;
  category_id?: number | null;
  broadcast_image_url?: string | null;
  rules: UpdateRoutingRuleItemPayload[];
}

export interface UnmergeProductResponse {
  master_product_id: number;
  status: string;
  restored_children_count: number;
  restored_child_ids: number[];
  message: string;
}

// ----------------------------------------------------------------------------
// Pricing
// ----------------------------------------------------------------------------

export interface PricingSettings {
  default_markup_percent: string;
  min_profit_egp: string;
  estimated_gateway_fee_percent: string;
  risk_reserve_egp: string;
  source: string;
  updated_at: string | null;
  updated_by: number | null;
  manual_usd_to_egp_rate?: string | null;
  live_usd_to_egp_rate?: string | null;
  rate_mode?: "MANUAL" | "AUTO_LIVE" | string;
  admin_spread_egp?: string | null;
  effective_usd_to_egp_rate?: string | null;
  live_rate_updated_at?: string | null;
  live_rate_source?: string | null;
  cryptobot_enabled?: boolean;
  cryptobot_configured?: boolean;
    cryptobot_active?: boolean;
    cryptobot_master_enabled?: boolean;
  cryptobot_network?: string;
    sha7nawy_enabled?: boolean;
    sha7nawy_configured?: boolean;
    sha7nawy_active?: boolean;
}

export interface ProductPriceBreakdown {
  product_id: number;
  product_name: string;
  supplier_cost_egp: string;
  suggested_price_egp: string;
  override_price_egp: string | null;
  final_customer_price_egp: string;
  estimated_gateway_fee_egp: string;
  gateway_fee_type: string;
  risk_reserve_egp: string;
  expected_profit_egp: string;
  profit_margin_pct: string;
  min_profit_required_egp: string;
  is_profitable: boolean;
  override_active: boolean;
  store_visible: boolean;
  supplier_available: boolean;
}


// ----------------------------------------------------------------------------
// Orders
// ----------------------------------------------------------------------------

export interface AdminOrderListItem {
  id: number;
  internal_order_id: string;
  status: string;
  quantity: number;
  customer_amount: string;
  currency: string;
  customer_id: number;
  telegram_user_id: number;
  username: string | null;
  product_id: number;
  product_name: string;
  failure_reason: string | null;
  created_at: string;
  updated_at: string;
  payment_status: string | null;
  supplier_status: string | null;
  wallet_method?: string | null;
  crypto_amount?: string | null;
  crypto_currency?: string | null;
  exchange_rate_snapshot?: string | null;
  gateway_transaction_id?: string | null;
}

export interface AdminOrderCustomerSummary {
  id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
}

export interface AdminOrderProductSummary {
  id: number;
  name: string;
  supplier_product_id: string;
}

export interface AdminOrderPaymentSummary {
  id: number;
  status: string;
  amount: string;
  currency: string;
  wallet_method: string;
  wallet_number_last4: string;
  gateway_transaction_id: string | null;
  gateway_reference: string | null;
  provider_status: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminOrderSupplierSummary {
  id: number;
  status: string;
  supplier_order_id: string | null;
  has_delivery_result: boolean;
  created_at: string;
  updated_at: string;
  fulfilled_at: string | null;
}

export interface AdminOrderDetail {
  id: number;
  internal_order_id: string;
  status: string;
  quantity: number;
  customer_price: string;
  customer_amount: string;
  supplier_cost: string;
  payment_fee: string;
  risk_reserve: string;
  gross_profit: string;
  net_profit: string;
  currency: string;
  supplier_cost_egp: string | null;
  gateway_fee_egp: string | null;
  risk_reserve_egp: string | null;
  customer_price_egp: string | null;
  profit_egp: string | null;
  supplier_cost_usdt: string | null;
  exchange_rate_snapshot: string | null;
  failure_reason: string | null;
  awaiting_input_correction: boolean;
  has_collected_inputs: boolean;
  customer: AdminOrderCustomerSummary | null;
  product: AdminOrderProductSummary | null;
  payment: AdminOrderPaymentSummary | null;
  supplier_order: AdminOrderSupplierSummary | null;
  created_at: string;
  updated_at: string;
  payment_confirmed_at: string | null;
  fulfilled_at: string | null;
  allowed_transitions: string[];
}

export interface AdminOrderPatchResponse {
  id: number;
  internal_order_id: string;
  old_status: string;
  new_status: string;
  reason: string;
  updated_at: string;
}

// ----------------------------------------------------------------------------
// Customers
// ----------------------------------------------------------------------------

export interface AdminCustomerListItem {
  id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  language_code: string | null;
  registered_at: string;
  last_activity_at: string;
  is_bot_blocked: boolean;
  blocked_at: string | null;
  order_count: number;
  total_spent: string;
  last_order_at: string | null;
}

export interface AdminCustomerOrderSummary {
  id: number;
  internal_order_id: string;
  status: string;
  customer_amount: string;
  currency: string;
  product_name: string;
  created_at: string;
}

export interface AdminCustomerWalletSummary {
  id: number;
  currency: string;
  balance: string;
  locked_balance: string;
  total_earned: string;
  total_spent: string;
  total_withdrawn: string;
  status: string;
}

export interface AdminCustomerWalletTransactionItem {
  id: number;
  wallet_sequence: number;
  available_delta: string;
  locked_delta: string;
  balance_after: string;
  locked_balance_after: string;
  type: string;
  reference_type: string;
  reference_id: string;
  idempotency_key: string | null;
  description: string | null;
  created_at: string;
}

export interface AdminCustomerWalletDetail {
  wallet: AdminCustomerWalletSummary | null;
  recent_transactions: AdminCustomerWalletTransactionItem[];
}

export interface AdminCustomerDetail {
  id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  language_code: string | null;
  registered_at: string;
  last_activity_at: string;
  is_bot_blocked: boolean;
  blocked_at: string | null;
  order_count: number;
  total_spent: string;
  last_order_at: string | null;
  recent_orders: AdminCustomerOrderSummary[];
  giveaway_participation_count: number;
  ticket_economy?: {
    available_tickets: number;
    total_earned_tickets: number;
    total_spent_tickets: number;
    gameplay_consumed: number;
    revoked_tickets: number;
  };
  wallet?: AdminCustomerWalletSummary | null;
}

// ----------------------------------------------------------------------------
// Promotions
// ----------------------------------------------------------------------------

export interface AdminPromotionsResponse {
  text: string;
  is_customized: boolean;
  max_length: number;
  updated_at: string | null;
}

// ----------------------------------------------------------------------------
// Giveaways
// ----------------------------------------------------------------------------

export interface AdminGiveawayListItem {
  id: number;
  name: string;
  status: string;
  prize_type?: string;
  product_id: number | null;
  product_name: string | null;
  winner_message?: string | null;
  auto_broadcast_winners?: boolean;
  ticket_count: number;
  winner_count: number;
  winners_claimed: number;
  starts_at: string | null;
  ends_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminGiveawayStatistics {
  total_tickets: number;
  winner_count: number;
  claimed_winners: number;
  remaining_prizes: number;
  total_attempts: number;
  unique_participants: number;
  losses: number;
  wins: number;
  already_claimed: number;
  win_probability_percent: number;
}

export interface AdminGiveawayDetail {
  id: number;
  name: string;
  description: string | null;
  status: string;
  prize_type?: string;
  product_id: number | null;
  product_name: string | null;
  winner_message?: string | null;
  auto_broadcast_winners?: boolean;
  ticket_count: number;
  winner_count: number;
  winning_ticket_numbers?: number[];
  cooldown_seconds: number;
  bonus_cooldown_seconds: number;
  starts_at: string | null;
  ends_at: string | null;
  ended_at: string | null;
  created_by: number | null;
  created_at: string;
  updated_at: string;
  statistics: AdminGiveawayStatistics;
  allowed_transitions: string[];
}

export interface UpdateGiveawayCooldownsPayload {
  cooldown_seconds?: number;
  bonus_cooldown_seconds?: number;
}

export interface AdminGiveawayTicketItem {
  id: number;
  number: number;
  is_winner: boolean;
  is_claimed: boolean;
  claimed_by_user_id: number | null;
  claimed_by_username: string | null;
  claimed_by_telegram_id: number | null;
  claimed_at: string | null;
}

export interface AdminGiveawayTicketsResponse {
  giveaway_id: number;
  tickets: AdminGiveawayTicketItem[];
  winning_ticket_numbers: number[];
  total: number;
}

export interface AdminGiveawayWinnerItem {
  id: number;
  user_id: number;
  telegram_user_id: number | null;
  username: string | null;
  ticket_id: number;
  fulfillment_status: string;
  order_id: number | null;
  won_at: string;
}

// ----------------------------------------------------------------------------
// Analytics
// ----------------------------------------------------------------------------

export interface AdminAnalyticsOverview {
  total_orders: number;
  completed_orders: number;
  pending_orders: number;
  cancelled_orders: number;
  failed_orders: number;
  refunded_orders: number;
  gross_revenue: string;
  net_revenue: string;
  estimated_profit: string;
  total_supplier_cost: string;
  total_customers: number;
  active_customers: number;
  new_customers_last_30d: number;
  generated_at: string;
}

export interface AdminSalesDayItem {
  date: string;
  orders: number;
  revenue: string;
  profit: string;
}

export interface AdminSalesResponse {
  date_from: string;
  date_to: string;
  days: AdminSalesDayItem[];
  total_orders: number;
  total_revenue: string;
  total_profit: string;
}

export interface AdminTopProductItem {
  product_id: number;
  product_name: string;
  units_sold: number;
  revenue: string;
  profit: string;
  order_count: number;
}

export interface AdminProductsAnalyticsResponse {
  top_products: AdminTopProductItem[];
  limit: number;
  status_filter: string;
}

export interface AdminCustomersAnalyticsResponse {
  total_customers: number;
  new_customers_last_30d: number;
  new_customers_last_7d: number;
  active_customers: number;
  repeat_customers: number;
  average_order_value: string;
  date_from: string | null;
  date_to: string | null;
}

// ----------------------------------------------------------------------------
// Providers & Catalog Approvals
// ----------------------------------------------------------------------------

export interface Provider {
  id: number;
  slug: string;
  name: string;
  is_active: boolean;
  product_count: number;
  pending_changes_count: number;
}

export interface ProviderWallet {
  provider_id: number;
  slug: string;
  name: string;
  is_active: boolean;
  configured: boolean;
  status: "ok" | "error" | "unconfigured";
  balance: number | string | null;
  currency: string | null;
  balance_egp?: number | string | null;
  rate_to_egp?: number | string | null;
  error_message?: string | null;
  updated_at: string;
}

export interface ProviderWalletsResponse {
  wallets: ProviderWallet[];
  updated_at: string;
}

export interface CatalogChange {
  id: number;
  provider_id: number;
  provider_name?: string | null;
  product_id: number | null;
  product_name?: string | null;
  supplier_product_id: string;
  change_type: "NEW_PRODUCT" | "PRICE_CHANGE" | "PRODUCT_UPDATE" | "PRODUCT_DISABLE" | "PRODUCT_REMOVE" | string;
  status: "PENDING" | "APPROVED" | "REJECTED" | "STALE" | string;
  current_data: Record<string, any>;
  proposed_data: Record<string, any>;
  created_at: string;
  updated_at: string;
  reviewed_at?: string | null;
  reviewed_by?: number | null;
  review_note?: string | null;
  applied_overrides?: Record<string, unknown> | null;
}

export interface CatalogApprovalsCountResponse {
  pending_count: number;
}

// ----------------------------------------------------------------------------
// Referral System
// ----------------------------------------------------------------------------

export interface ReferralSettingsResponse {
  is_enabled: boolean;
  tier1_enabled: boolean;
  tier1_reward_mode: "GIVEAWAY" | "LUCKY_BOX" | "WALLET";
  tier1_giveaway_id: number | null;
  tier1_giveaway_name: string | null;
  tier1_reward_friend: boolean;
  tier1_wallet_amount: number;
  tier1_wallet_friend_amount: number;
  tier1_win_rate_percent: number;
  tier1_daily_cap: number;
  tier1_prize_text: string;
  tier2_enabled: boolean;
  tier2_min_order_amount: number;
  tier2_win_rate_percent: number;
  tier2_product_id: number | null;
  tier2_product_name: string | null;
  tier2_reward_friend: boolean;
  anti_fraud_same_phone: boolean;
  updated_at: string;
  updated_by: string;
}

export interface ReferralSettingsUpdateRequest {
  is_enabled?: boolean;
  tier1_enabled?: boolean;
  tier1_reward_mode?: "GIVEAWAY" | "LUCKY_BOX" | "WALLET";
  tier1_giveaway_id?: number | null;
  tier1_reward_friend?: boolean;
  tier1_wallet_amount?: number;
  tier1_wallet_friend_amount?: number;
  tier1_win_rate_percent?: number;
  tier1_daily_cap?: number;
  tier1_prize_text?: string;
  tier2_enabled?: boolean;
  tier2_min_order_amount?: number;
  tier2_win_rate_percent?: number;
  tier2_product_id?: number | null;
  tier2_reward_friend?: boolean;
  anti_fraud_same_phone?: boolean;
}

export interface ReferralStatsResponse {
  total_referrals: number;
  converted_referrals: number;
  rejected_referrals: number;
  conversion_rate_percent: number;
  total_chances_issued: number;
  total_chances_claimed: number;
  total_wins: number;
}

export interface ReferralListItem {
  id: number;
  referrer_id: number;
  referrer_telegram_id: number | null;
  referrer_name: string | null;
  referee_id: number;
  referee_telegram_id: number | null;
  referee_name: string | null;
  status: "PENDING" | "CONVERTED" | "REJECTED";
  qualifying_order_id: number | null;
  created_at: string;
  converted_at: string | null;
}

export interface ReferralListResponse {
  items: ReferralListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ReferralCompetition {
  id: number;
  name: string;
  description: string | null;
  status: "SCHEDULED" | "ACTIVE" | "COMPLETED" | "EXPIRED" | "CANCELLED";
  starts_at: string;
  ends_at: string;
  target_referrals: number;
  reward_type: "WALLET" | "GIVEAWAY" | "LUCKY_BOX" | "PROMO_CODE";
  reward_config: Record<string, any>;
  announcement_mode: "OFF" | "MANUAL_DRAFT" | "AUTO_BROADCAST";
  winner_user_id: number | null;
  winner_display_name: string | null;
  winner_reached_at: string | null;
  winner_referral_count: number | null;
  completed_at: string | null;
  reward_status: "NONE" | "PENDING" | "GRANTED" | "FAILED";
  reward_reference: Record<string, any> | null;
  announcement_status: "NONE" | "DRAFT_CREATED" | "BROADCAST_SENT" | "FAILED";
  created_at: string;
  updated_at: string;
}

export interface ReferralCompetitionLeaderboardEntry {
  rank: number;
  user_id: number;
  telegram_user_id: number | null;
  username: string | null;
  display_name: string;
  referral_count: number;
  progress_percent: number;
  distance_to_target: number;
  last_referral_at: string | null;
}

export interface ReferralCompetitionLiveResponse {
  id: number;
  name: string;
  description: string | null;
  status: "SCHEDULED" | "ACTIVE" | "COMPLETED" | "EXPIRED" | "CANCELLED";
  starts_at: string | null;
  ends_at: string | null;
  target_referrals: number;
  total_valid_referrals: number;
  leader: ReferralCompetitionLeaderboardEntry | null;
  leaderboard: ReferralCompetitionLeaderboardEntry[];
  winner: {
    user_id: number;
    telegram_user_id: number | null;
    username: string | null;
    display_name: string;
    won_at: string | null;
    final_score: number;
  } | null;
  reward_type: "WALLET" | "GIVEAWAY" | "LUCKY_BOX" | "PROMO_CODE";
  reward_config: Record<string, any>;
  reward_status: "NONE" | "PENDING" | "GRANTED" | "FAILED";
  reward_reference: Record<string, any> | null;
  announcement_mode: "OFF" | "MANUAL_DRAFT" | "AUTO_BROADCAST";
  announcement_status: "NONE" | "DRAFT_CREATED" | "BROADCAST_SENT" | "FAILED";
  last_updated: string;
}

export interface CreateReferralCompetitionRequest {
  name: string;
  description?: string;
  target_referrals: number;
  starts_at: string;
  ends_at: string;
  reward_type: "WALLET" | "GIVEAWAY" | "LUCKY_BOX" | "PROMO_CODE";
  reward_config?: Record<string, any>;
  announcement_mode: "OFF" | "MANUAL_DRAFT" | "AUTO_BROADCAST";
}

// ----------------------------------------------------------------------------
// Broadcast Messages
// ----------------------------------------------------------------------------

export interface BroadcastStatsResponse {
  total_registered_users: number;
  recent_broadcasts: {
    id: number;
    admin_id: number | null;
    created_at: string;
    total: number;
    sent: number;
    failed: number;
    has_image: boolean;
    has_video?: boolean;
    message_preview: string;
  }[];
}

export interface BroadcastResponse {
  success: boolean;
  total_users: number;
  sent: number;
  failed: number;
  has_image: boolean;
  has_video?: boolean;
}

export interface BroadcastPreviewResponse {
  success: boolean;
  preview_sent_to: number;
  has_image: boolean;
  has_video?: boolean;
  warning?: string | null;
}

export interface BroadcastPreset {
  id: number;
  event_type: "NEW_PRODUCT" | "PRICE_DROP" | "BACK_IN_STOCK" | "PROMOTION" | string;
  name: string;
  template_text: string;
  button_text_template: string;
  is_enabled: boolean;
  auto_broadcast: boolean;
  created_at: string;
  updated_at: string;
}

export interface BroadcastPresetUpdateRequest {
  name?: string;
  template_text?: string;
  button_text_template?: string;
  is_enabled?: boolean;
  auto_broadcast?: boolean;
}

export interface BroadcastDraftLiveParity {
  product_found: boolean;
  is_active?: boolean;
  store_visible?: boolean;
  availability?: boolean;
  live_price?: string;
  draft_price?: string;
  live_stock?: number;
  matches_live: boolean;
}

export interface BroadcastDraft {
  id: number;
  event_type: "NEW_PRODUCT" | "PRICE_DROP" | "BACK_IN_STOCK" | "PROMOTION" | "MANUAL" | string;
  product_id: number | null;
  product_name: string | null;
  status: "PENDING_APPROVAL" | "APPROVED" | "SENT" | "SUPERSEDED" | "DISMISSED";
  message_text: string;
  image_url: string | null;
  button_text: string | null;
  button_url: string | null;
  snapshot_data: Record<string, any>;
  sent_stats: {
    total: number;
    sent: number;
    failed: number;
  } | null;
  live_parity: BroadcastDraftLiveParity | null;
  created_at: string;
  updated_at: string;
  reviewed_at: string | null;
  reviewed_by: number | null;
}

export interface BroadcastDraftUpdateRequest {
  message_text?: string;
  image_url?: string;
  button_text?: string;
  button_url?: string;
}

export interface BroadcastDraftsCountResponse {
  pending_count: number;
}

export interface BroadcastDraftsListResponse {
  items: BroadcastDraft[];
  total: number;
  page: number;
  page_size: number;
}

export interface NewUserWelcomeConfig {
  id: number;
  is_enabled: boolean;
  message_text: string;
  image_url: string | null;
  button_text: string | null;
  button_url: string | null;
  created_at: string;
  updated_at: string;
  updated_by: string;
}

export interface NewUserWelcomeUpdateRequest {
  is_enabled?: boolean;
  message_text?: string;
  image_url?: string | null;
  clear_image?: boolean;
  button_text?: string | null;
  button_url?: string | null;
  clear_button?: boolean;
}

export interface NewUserWelcomeTestResponse {
  success: boolean;
  test_sent_to: number;
  has_image: boolean;
  warning?: string | null;
}


// ----------------------------------------------------------------------------
// Promo Codes & Coupons
// ----------------------------------------------------------------------------

export interface AdminPromoCodeItem {
  id: number;
  code: string;
  description: string | null;
  reward_type?: "DISCOUNT" | "GIVEAWAY_CHANCE" | "PRODUCT" | "MESSAGE";
  discount_type: "PERCENTAGE" | "FIXED";
  discount_value: number;
  max_discount_amount: number | null;
  min_order_amount: number;
  max_uses: number | null;
  max_uses_per_user: number;
  used_count: number;
  is_active: boolean;
  allow_below_cost: boolean;
  valid_from: string | null;
  valid_until: string | null;
  applicable_product_id: number | null;
  applicable_product_name?: string | null;
  applicable_category_id: number | null;
  applicable_category_name?: string | null;
  giveaway_id?: number | null;
  giveaway_name?: string | null;
  giveaway_chance_count?: number;
  reward_product_id?: number | null;
  reward_product_name?: string | null;
  reward_message?: string | null;
  exhausted_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PromoCodeSummaryMetrics {
  total_codes: number;
  active_codes: number;
  total_redemptions: number;
  total_discount_given: number;
}

export interface PromoCodeListResponse {
  items: AdminPromoCodeItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  metrics: PromoCodeSummaryMetrics;
}

export interface PromoCodeUsageItem {
  id: number;
  promocode_id: number;
  user_id: number;
  telegram_user_id: number | null;
  telegram_username: string | null;
  order_id: number | null;
  internal_order_id: string | null;
  discount_amount: number;
  reward_details?: string | null;
  used_at: string;
}

export interface PromoCodeUsageResponse {
  items: PromoCodeUsageItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface PromoCodeCreateRequest {
  code: string;
  description?: string | null;
  reward_type?: "DISCOUNT" | "GIVEAWAY_CHANCE" | "PRODUCT" | "MESSAGE";
  discount_type?: "PERCENTAGE" | "FIXED";
  discount_value?: number;
  max_discount_amount?: number | null;
  min_order_amount?: number;
  max_uses?: number | null;
  max_uses_per_user?: number;
  is_active?: boolean;
  allow_below_cost?: boolean;
  valid_from?: string | null;
  valid_until?: string | null;
  applicable_product_id?: number | null;
  applicable_category_id?: number | null;
  giveaway_id?: number | null;
  giveaway_chance_count?: number;
  reward_product_id?: number | null;
  reward_message?: string | null;
  exhausted_message?: string | null;
}

export interface PromoCodeUpdateRequest {
  description?: string | null;
  reward_type?: "DISCOUNT" | "GIVEAWAY_CHANCE" | "PRODUCT" | "MESSAGE";
  discount_type?: "PERCENTAGE" | "FIXED";
  discount_value?: number;
  max_discount_amount?: number | null;
  min_order_amount?: number;
  max_uses?: number | null;
  max_uses_per_user?: number;
  is_active?: boolean;
  allow_below_cost?: boolean;
  valid_from?: string | null;
  valid_until?: string | null;
  applicable_product_id?: number | null;
  applicable_category_id?: number | null;
  giveaway_id?: number | null;
  giveaway_chance_count?: number;
  reward_product_id?: number | null;
  reward_message?: string | null;
  exhausted_message?: string | null;
}

export interface CustomerNotificationSettings {
  new_customer_enabled: boolean;
  topic_thread_id: number | null;
  topic_name: string;
  updated_at: string;
  updated_by: string;
}

export interface CustomerNotificationSettingsUpdateRequest {
  new_customer_enabled?: boolean;
  topic_thread_id?: number | null;
  topic_name?: string;
}

export interface GiveawayNotificationSettings {
  enabled: boolean;
  updated_at: string;
  updated_by: string;
}

export interface GiveawayNotificationSettingsUpdateRequest {
  enabled?: boolean;
}

export interface GiveawayAttemptNotificationSettings {
  enabled: boolean;
  topic_thread_id: number | null;
  topic_name: string;
  updated_at: string;
  updated_by: string;
}

export interface GiveawayAttemptNotificationSettingsUpdateRequest {
  enabled?: boolean;
  topic_thread_id?: number | null;
  topic_name?: string;
}

export interface LuckAttemptNotificationSettings {
  enabled: boolean;
  topic_thread_id: number | null;
  topic_name: string;
  updated_at: string;
  updated_by: string;
}

export interface LuckAttemptNotificationSettingsUpdateRequest {
  enabled?: boolean;
  topic_thread_id?: number | null;
  topic_name?: string;
}
