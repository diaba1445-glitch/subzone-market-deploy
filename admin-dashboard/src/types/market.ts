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
  image_url: string | null;
  in_stock: boolean;
  available_quantity: number;
  platform_key: string | null;
  custom_emoji_id: string | null;
  is_team_invite: boolean;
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
  wallet_method: "vf_cash" | "or_cash" | "et_cash";
  wallet_number: string;
  promocode?: string;
  collected_inputs?: Record<string, string>;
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
}

export interface MarketCustomerProfile {
  id: number;
  telegram_user_id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  language_code: string | null;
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
  miniapp_url: string;
  wallets: MarketWalletConfig[];
}
