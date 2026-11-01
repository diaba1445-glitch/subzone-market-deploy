export interface MarketCategory {
  id: number;
  slug: string;
  name: string;
  products_count: number;
}

export interface MarketProduct {
  id: number;
  supplier_product_id: string;
  name: string;
  display_name: string;
  description: string | null;
  price: string;
  currency: string;
  category_id: number | null;
  category_name: string | null;
  duration: string | null;
  delivery_type: string | null;
  purchase_mode?: "DIRECT" | "SUPPORT_ASSISTED" | string;
  support_purchase_status?: "AVAILABLE" | "SOLD_OUT" | string;
  fulfillment_source?: "SUPPLIER" | "OWN_STOCK" | string;
  image_url: string | null;
  in_stock: boolean;
  available_quantity: number;
  platform_key: string | null;
  custom_emoji_id: string | null;
  is_team_invite: boolean;
  is_featured?: boolean;
  original_price?: string | null;
  price_usdt?: string | null;
  manual_usdt_price?: string | null;
}

export interface MarketProductDetail extends MarketProduct {
  instructions: string | null;
  required_inputs: Array<{
    field: string;
    label: string;
    type: string;
    required: boolean;
    placeholder?: string;
    description?: string;
  }>;
}

export interface PromoValidateResult {
  valid: boolean;
  message: string;
  discount_amount: string;
  original_amount: string;
  final_amount: string;
}

export interface MarketCheckoutPayload {
  product_id: number;
  quantity: number;
  wallet_method: "vf_cash" | "or_cash" | "et_cash" | "subzone_wallet" | "cryptobot";
  wallet_number?: string;
  promocode?: string;
  collected_inputs?: Record<string, string>;
}

export interface CustomerWalletInfo {
  currency: string;
  balance: number;
  locked_balance: number;
  total_earned: number;
  total_spent: number;
  deposit_cooldown_remaining_seconds?: number;
}

export interface CustomerWalletHistoryItem {
  id: number;
  wallet_sequence: number;
  type: string;
  label_ar: string;
  amount: number;
  balance_after: number;
  currency: string;
  reference_type: string;
  reference_id: string;
  created_at: string;
}

export interface CustomerWalletHistoryResponse {
  items: CustomerWalletHistoryItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface MarketCheckoutResult {
  order_id: number;
  internal_order_id: string;
  status: string;
  customer_amount: string;
  currency: string;
  wallet_method: string;
  wallet_number: string;
  gateway_reference: string | null;
  message: string;
  instructions: string;
  created_at: string;
  pay_url?: string | null;
  crypto_amount?: string | null;
  crypto_currency?: string | null;
  exchange_rate_snapshot?: string | null;
}

export interface MarketOrderSummary {
  id: number;
  internal_order_id: string;
  product_id: number;
  product_name: string;
  quantity: number;
  status: string;
  customer_amount: string;
  currency: string;
  wallet_method: string | null;
  crypto_amount?: string | null;
  crypto_currency?: string | null;
  exchange_rate_snapshot?: string | null;
  created_at: string;
  is_fulfilled: boolean;
}

export interface MarketOrderDetail {
  id: number;
  internal_order_id: string;
  product_id: number;
  product_name: string;
  quantity: number;
  customer_price: string;
  customer_amount: string;
  discount_amount: string;
  currency: string;
  status: string;
  wallet_method: string | null;
  wallet_number_last4: string | null;
  gateway_reference: string | null;
  delivery_codes: string[];
  delivery_instructions: string | null;
  is_fulfilled: boolean;
  payment_instructions: string | null;
  failure_reason: string | null;
  created_at: string;
  payment_confirmed_at: string | null;
  fulfilled_at: string | null;
  crypto_amount?: string | null;
  crypto_currency?: string | null;
  exchange_rate_snapshot?: string | null;
  pay_url?: string | null;
}

export interface MarketCustomerProfile {
  id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  language_code: string | null;
  photo_url?: string | null;
  token: string;
}

export interface MarketAccountInfo {
  user_id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  language_code: string | null;
  orders_count: number;
  completed_orders_count: number;
  referral_code: string;
  referral_link: string;
  referrals_count: number;
  referral_reward_balance: string;
  available_silver_boxes: number;
  available_gold_boxes: number;
  available_giveaway_tickets?: number;
}

export interface MarketWalletConfig {
  id: string;
  name: string;
  name_ar: string;
  color: string;
  badge: string;
}

export interface MarketConfig {
  app_name: string;
  app_version: string;
  currency: string;
  bot_username: string;
  support_username: string;
  support_url: string;
  miniapp_url: string;
  wallets: MarketWalletConfig[];
  effective_usd_to_egp_rate?: string | number | null;
  rate_mode?: string;
  sha7nawy_enabled?: boolean;
  sha7nawy_active?: boolean;
  cryptobot_enabled?: boolean;
  max_product_quantity?: number;
}

export interface MarketGiveaway {
  id: number;
  name: string;
  description: string | null;
  prize_product_id: number | null;
  prize_name: string;
  prize_image_url: string | null;
  ticket_count: number;
  winner_count: number;
  win_probability_percent: number;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  is_winner: boolean;
  is_cooldown: boolean;
  remaining_cooldown_seconds: number;
  remaining_free_cooldown_seconds: number;
  remaining_bonus_cooldown_seconds: number;
  cooldown_seconds: number;
  bonus_cooldown_seconds: number;
  available_chances: number;
  server_time?: string | null;
}

export interface MarketGiveawayDetail extends MarketGiveaway {
  claimed_ticket_numbers: number[];
}

export interface GiveawayPickResult {
  type: "WIN" | "LOSS" | "COOLDOWN_ACTIVE" | "ALREADY_CLAIMED" | "ALREADY_WON" | "EXPIRED_OR_ENDED";
  message: string;
  ticket_number: number;
  remaining_cooldown_seconds: number;
  remaining_free_cooldown_seconds?: number;
  remaining_bonus_cooldown_seconds?: number;
  cooldown_seconds?: number;
  bonus_cooldown_seconds?: number;
  attempt_type?: "FREE" | "BONUS" | null;
  remaining_chances: number;
  prize_name?: string | null;
  winner_order_id?: number | null;
  server_time?: string | null;
}

export interface PromoRedeemResult {
  ok: boolean;
  message: string;
  reward_type?: string | null;
  reward_details: Record<string, any>;
}

export interface LuckyBoxesInfo {
  available_silver: number;
  available_gold: number;
  friends_joined: number;
  friends_purchased: number;
  available_giveaway_tickets?: number;
}

export interface OpenLuckyBoxResult {
  ok: boolean;
  result: "WIN" | "LOSS";
  tier: "SILVER" | "GOLD";
  box_number: number;
  reward_details: string;
}

// ---------------------------------------------------------------------------
// Phase 8 Economy & Telegram Mini App Types
// ---------------------------------------------------------------------------

export type WithdrawalStatus =
  | "REQUESTED"
  | "APPROVED"
  | "PROCESSING"
  | "PAID"
  | "REJECTED"
  | "CANCELLED"
  | "FAILED";

export type WithdrawalDestinationType = "vodafone_cash" | "instapay" | "bank_account";

export interface CustomerWithdrawalItem {
  id: number;
  internal_withdrawal_id: string;
  amount: number | string;
  currency: string;
  status: WithdrawalStatus | string;
  destination_type: WithdrawalDestinationType | string;
  destination_account: string; // Always masked by backend
  created_at: string;
  updated_at: string;
  terminal_at: string | null;
}

export interface CustomerWithdrawalCreateRequest {
  amount: number;
  destination_type: string;
  destination_account: string;
  beneficiary_name?: string;
  idempotency_key: string;
}

export interface CustomerWithdrawalsResponse {
  items: CustomerWithdrawalItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CustomerTicketBalanceResponse {
  customer_id: number;
  available_tickets: number;
  total_earned: number;
  total_spent: number;
  updated_at: string;
}

export interface CustomerTicketLedgerEntry {
  sequence: number;
  delta: number;
  balance_after: number;
  source_type: string;
  description?: string | null;
  created_at: string;
}

export interface CustomerTicketHistoryResponse {
  items: CustomerTicketLedgerEntry[];
  total: number;
  limit: number;
  offset: number;
}

export interface LuckEventPrize {
  id: number;
  name: string;
  tier: string;
  amount: number | string;
  currency: string;
  initial_quantity: number;
  remaining_quantity: number;
}

export interface LuckEventListItem {
  id: number;
  slug: string;
  name: string;
  banner_image_url: string | null;
  ticket_cost: number;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  total_prizes_count: number;
  remaining_prizes_count: number;
  currency: string;
}

export interface LuckEventDetail extends LuckEventListItem {
  description: string | null;
  rules_html: string | null;
  prizes: LuckEventPrize[];
}

export interface LuckPlayRequest {
  attempt_id: string;
  tickets_to_spend?: number;
  currency?: string;
}

export interface LuckPlayResponse {
  attempt_id: string;
  is_win: boolean;
  prize_amount: number | string | null;
  currency: string;
  ticket_transaction_id: number;
  wallet_transaction_id: number | null;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Wallet Deposits via Payment Gateway
// ---------------------------------------------------------------------------

export type DepositWalletMethod = "vf_cash" | "or_cash" | "et_cash" | "cryptobot";

export interface CustomerDepositCreateRequest {
  amount: number;
  wallet_method: DepositWalletMethod;
  wallet_number: string;
  idempotency_key: string;
}

export interface CustomerDepositItem {
  id: number;
  internal_deposit_id: string;
  amount: number;
  currency: string;
  status: "PENDING" | "COMPLETED" | "FAILED" | "CANCELLED" | string;
  wallet_method: string;
  wallet_number_last4: string;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  instruction?: string | null;
  /** GAP-13: Backend-recorded failure reason for FAILED deposits */
  failure_reason?: string | null;
  cooldown_remaining_seconds?: number;
  deposit_amount_crypto?: number | string | null;
  crypto_asset?: string | null;
  exchange_rate_snapshot?: number | string | null;
  pay_url?: string | null;
}

export interface CustomerDepositsResponse {
  items: CustomerDepositItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

// ---------------------------------------------------------------------------
// GAP-14: Luck attempt history types
// ---------------------------------------------------------------------------

export interface LuckAttemptHistoryItem {
  attempt_id: string;
  event_id: number;
  event_name: string | null;
  is_win: boolean;
  tickets_burned: number;
  prize_credited: number | string;
  currency: string;
  created_at: string;
}

export interface LuckAttemptHistoryResponse {
  items: LuckAttemptHistoryItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

// ---------------------------------------------------------------------------
// Customer Promotional Campaigns (Events Hub -> Campaigns)
// ---------------------------------------------------------------------------

export interface CustomerCampaignPrize {
  rank: number;
  prize_type?: string;
  prize_title: string;
  prize_description?: string | null;
  prize_image_url?: string | null;
  winner_count: number;
}

export interface CustomerCampaignRule {
  rule_type: string;
  tickets_awarded: number;
  min_order_amount?: number | null;
}

export interface CustomerCampaignWonPrize {
  prize_title: string;
  prize_image_url?: string | null;
  winning_ticket_number: number;
  claim_reference: string;
  fulfillment_status: string;
  claimed_at?: string | null;
}

export interface CustomerCampaignDetail {
  id: number;
  campaign_id?: number;
  title: string;
  description: string | null;
  banner_image_url: string | null;
  status: string;
  starts_at: string;
  ends_at: string;
  remaining_seconds: number;
  user_tickets: number;
  ticket_share_percent: number;
  total_campaign_tickets: number;
  draw_status?: string | null;
  result?: "WON" | "NOT_WINNER" | "NOT_DRAWN_NO_RESULT" | string;
  prizes: CustomerCampaignPrize[];
  rules: CustomerCampaignRule[];
  won_prize?: CustomerCampaignWonPrize | null;
}

export interface CustomerCampaignWonPrizeSummary {
  winner_id: number;
  campaign_id: number;
  prize_title: string;
  prize_image_url?: string | null;
  claim_reference: string;
  fulfillment_status: string;
  claimed_at?: string | null;
}

export interface CustomerActiveCampaignResponse {
  campaign: CustomerCampaignDetail | null;
  won_prizes: CustomerCampaignWonPrizeSummary[];
}

export interface CustomerCampaignHistoryItem {
  campaign_id: number;
  title: string;
  description: string | null;
  banner_image_url: string | null;
  status: string;
  starts_at: string;
  ends_at: string;
  user_tickets: number;
  total_campaign_tickets: number;
  draw_status: string | null;
  result: "WON" | "NOT_WINNER" | "NOT_DRAWN_NO_RESULT";
  prizes: CustomerCampaignPrize[];
  won_prize: CustomerCampaignWonPrize | null;
}

export interface CustomerCampaignHistoryResponse {
  items: CustomerCampaignHistoryItem[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
}
