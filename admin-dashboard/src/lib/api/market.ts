import {
  MarketAccountInfo,
  MarketCategory,
  MarketCheckoutPayload,
  MarketCheckoutResult,
  MarketConfig,
  MarketCustomerProfile,
  MarketGiveaway,
  MarketGiveawayDetail,
  GiveawayPickResult,
  PromoRedeemResult,
  LuckyBoxesInfo,
  OpenLuckyBoxResult,
  MarketOrderDetail,
  MarketOrderSummary,
  MarketProduct,
  MarketProductDetail,
  PromoValidateResult,
  CustomerWalletInfo,
  CustomerWalletHistoryResponse,
  CustomerWithdrawalItem,
  CustomerWithdrawalCreateRequest,
  CustomerWithdrawalsResponse,
  CustomerTicketBalanceResponse,
  CustomerTicketHistoryResponse,
  LuckEventListItem,
  LuckEventDetail,
  LuckPlayRequest,
  LuckPlayResponse,
  CustomerDepositCreateRequest,
  CustomerDepositItem,
  CustomerDepositsResponse,
  LuckAttemptHistoryResponse,
  CustomerActiveCampaignResponse,
  CustomerCampaignHistoryResponse,
  CustomerCampaignDetail,
  CustomerCampaignHistoryItem,
} from "@/types/market";

// In the browser, relative paths route through the Next.js BFF proxy at /api/v1/...
const API_BASE = "/api/v1/market";

const CUSTOMER_TOKEN_KEY = "subzone_customer_token";
let cachedCustomerToken: string | null = null;
let cachedInitData: string | null = null;

export function setCustomerAuth(token: string | null, initData: string | null = null) {
  cachedCustomerToken = token || null;
  if (initData) cachedInitData = initData;
  if (typeof window !== "undefined") {
    if (token) {
      localStorage.setItem(CUSTOMER_TOKEN_KEY, token);
    } else {
      localStorage.removeItem(CUSTOMER_TOKEN_KEY);
    }
  }
}

export function getCustomerToken(): string | null {
  if (typeof window !== "undefined") {
    const token = localStorage.getItem(CUSTOMER_TOKEN_KEY);
    if (token) return token;
  }
  return cachedCustomerToken;
}

// ---------------------------------------------------------------------------
// Typed error class — carries HTTP status so callers can branch on it
// ---------------------------------------------------------------------------

export class MarketApiError extends Error {
  status: number;
  code?: string;
  raw?: unknown;
  retryAfterSeconds?: number;

  constructor(
    status: number,
    message: string,
    code?: string,
    raw?: unknown,
    retryAfterSeconds?: number
  ) {
    super(message);
    this.name = "MarketApiError";
    this.status = status;
    this.code = code;
    this.raw = raw;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/** Extract the best user-facing message from a FastAPI error JSON body. */
function extractErrorMessage(
  body: unknown,
  status: number
): { message: string; code?: string; retryAfterSeconds?: number } {
  if (body && typeof body === "object") {
    const b = body as Record<string, unknown>;
    const detail = b["detail"];

    // FastAPI validation errors: array of {msg, loc}
    if (Array.isArray(detail)) {
      const msgs = detail
        .map((e: unknown) => {
          if (e && typeof e === "object") {
            const err = e as Record<string, unknown>;
            return String(err["msg"] || "Invalid input");
          }
          return "Invalid input";
        })
        .join(", ");
      return { message: msgs };
    }

    // Structured detail object: {message, code, retry_after_seconds}
    if (detail && typeof detail === "object") {
      const d = detail as Record<string, unknown>;
      const retryAfter =
        typeof d["retry_after_seconds"] === "number"
          ? d["retry_after_seconds"]
          : undefined;
      return {
        message: String(d["message"] || d["msg"] || "An error occurred"),
        code: d["code"] ? String(d["code"]) : undefined,
        retryAfterSeconds: retryAfter,
      };
    }

    // Simple string detail
    if (typeof detail === "string" && detail) {
      return { message: detail };
    }

    // Fallback to top-level message field
    if (typeof b["message"] === "string") {
      return { message: b["message"] };
    }
  }

  // Status-based fallbacks
  if (status === 401) return { message: "Your session has expired. Please sign in again." };
  if (status === 403) return { message: "You do not have permission to perform this action." };
  if (status === 409) return { message: "A conflict occurred. Please refresh and try again." };
  if (status === 429) return { message: "Too many requests. Please wait a moment and try again." };
  if (status >= 500) return { message: "A server error occurred. Please try again shortly." };
  return { message: `Request failed (${status})` };
}

async function request<T>(
  endpoint: string,
  options: RequestInit = {},
  params?: Record<string, string | number | boolean | null | undefined>
): Promise<T> {
  const url = new URL(API_BASE + endpoint, typeof window !== "undefined" ? window.location.origin : "http://localhost:3000");

  if (params) {
    Object.entries(params).forEach(([key, val]) => {
      if (val !== null && val !== undefined && val !== "") {
        url.searchParams.set(key, String(val));
      }
    });
  }

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };

  const token = getCustomerToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (cachedInitData) {
    headers["X-Telegram-Init-Data"] = cachedInitData;
  }

  let res: Response;
  try {
    res = await fetch(url.toString(), {
      ...options,
      headers,
    });
  } catch {
    // Network / DNS / CORS failure
    throw new MarketApiError(0, "Network error. Please check your connection and try again.");
  }

  let body: unknown = null;
  const rawText = await res.text().catch(() => "");
  if (rawText && rawText.trim()) {
    try {
      body = JSON.parse(rawText);
    } catch {
      body = { detail: rawText };
    }
  }

  if (!res.ok) {
    const { message, code, retryAfterSeconds: extractedRetryAfter } = extractErrorMessage(body, res.status);
    const retryHeader = res.headers?.get("retry-after") || res.headers?.get("Retry-After");
    const headerSeconds = retryHeader && !isNaN(Number(retryHeader)) ? Number(retryHeader) : undefined;
    const retryAfterSeconds = extractedRetryAfter ?? headerSeconds;
    throw new MarketApiError(res.status, message, code, body, retryAfterSeconds);
  }

  return body as T;
}

export async function getMarketConfig(): Promise<MarketConfig> {
  return request<MarketConfig>("/config");
}

export async function getMarketCategories(): Promise<MarketCategory[]> {
  return request<MarketCategory[]>("/categories");
}

export async function getMarketProducts(params?: {
  category_id?: number;
  search?: string;
}): Promise<MarketProduct[]> {
  return request<MarketProduct[]>("/products", {}, params);
}

export async function getMarketProductDetails(productId: number): Promise<MarketProductDetail> {
  return request<MarketProductDetail>(`/products/${productId}`);
}

export async function authenticateTelegramCustomer(initData: string): Promise<MarketCustomerProfile> {
  cachedInitData = initData;
  const profile = await request<MarketCustomerProfile>("/auth/telegram", {
    method: "POST",
    body: JSON.stringify({ init_data: initData }),
  });
  setCustomerAuth(profile.token, initData);
  return profile;
}

export async function validatePromocode(
  code: string,
  productId: number,
  quantity: number = 1
): Promise<PromoValidateResult> {
  return request<PromoValidateResult>("/promocodes/validate", {
    method: "POST",
    body: JSON.stringify({ code, product_id: productId, quantity }),
  });
}

export async function checkoutMarket(payload: MarketCheckoutPayload): Promise<MarketCheckoutResult> {
  return request<MarketCheckoutResult>("/checkout", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface SupportPurchaseInquiryResult {
  id: number;
  reference: string;
  status: string;
  support_url: string;
  created_at: string;
}

export interface SupportPurchaseInquiryOptions {
  payment_method_unavailable?: boolean;
  currency?: "EGP" | "USD";
  quoted_total?: string;
}

export async function createSupportPurchaseInquiry(
  productId: number,
  quantity: number,
  options: SupportPurchaseInquiryOptions = {},
): Promise<SupportPurchaseInquiryResult> {
  return request<SupportPurchaseInquiryResult>("/purchase-inquiries", {
    method: "POST",
    body: JSON.stringify({ product_id: productId, quantity, ...options }),
  });
}

export async function getCustomerOrders(): Promise<MarketOrderSummary[]> {
  return request<MarketOrderSummary[]>("/orders");
}

export async function getCustomerOrderDetail(orderId: number): Promise<MarketOrderDetail> {
  return request<MarketOrderDetail>(`/orders/${orderId}`);
}

export async function cancelCustomerOrder(orderId: number): Promise<{ ok: boolean; message: string }> {
  return request<{ ok: boolean; message: string }>(`/orders/${orderId}/cancel`, {
    method: "POST",
  });
}

export async function getCustomerAccount(): Promise<MarketAccountInfo> {
  return request<MarketAccountInfo>("/account");
}

export async function getMarketGiveaways(): Promise<MarketGiveaway[]> {
  return request<MarketGiveaway[]>("/giveaways");
}

export async function getMarketGiveawayDetail(giveawayId: number): Promise<MarketGiveawayDetail> {
  return request<MarketGiveawayDetail>(`/giveaways/${giveawayId}`);
}

export async function pickGiveawayTicket(
  giveawayId: number,
  ticketNumber: number
): Promise<GiveawayPickResult> {
  return request<GiveawayPickResult>(`/giveaways/${giveawayId}/pick`, {
    method: "POST",
    body: JSON.stringify({ ticket_number: ticketNumber }),
  });
}

export async function redeemStandalonePromoCode(code: string): Promise<PromoRedeemResult> {
  return request<PromoRedeemResult>("/promocodes/redeem", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
}

export async function getLuckyBoxes(): Promise<LuckyBoxesInfo> {
  return request<LuckyBoxesInfo>("/referrals/boxes");
}

export async function openLuckyBox(
  tier: "SILVER" | "GOLD",
  boxNumber: number
): Promise<OpenLuckyBoxResult> {
  return request<OpenLuckyBoxResult>("/referrals/boxes/open", {
    method: "POST",
    body: JSON.stringify({ tier, box_number: boxNumber }),
  });
}

export async function getCustomerWallet(): Promise<CustomerWalletInfo> {
  const data = await request<Record<string, unknown>>("/me/wallet");
  return {
    ...(data as unknown as CustomerWalletInfo),
    balance: Number(data?.balance ?? 0),
    locked_balance: Number(data?.locked_balance ?? 0),
    total_earned: Number(data?.total_earned ?? 0),
    total_spent: Number(data?.total_spent ?? 0),
    deposit_cooldown_remaining_seconds: Number(data?.deposit_cooldown_remaining_seconds ?? 0),
  };
}

export async function getCustomerWalletHistory(
  page: number = 1,
  pageSize: number = 20
): Promise<CustomerWalletHistoryResponse> {
  const data = await request<Record<string, unknown>>("/me/wallet/history", {}, { page, page_size: pageSize });
  return {
    ...(data as unknown as CustomerWalletHistoryResponse),
    items: ((data?.items as Record<string, unknown>[]) || []).map((it) => ({
      ...(it as unknown as CustomerWalletHistoryResponse["items"][number]),
      amount: Number(it?.amount ?? 0),
      balance_after: Number(it?.balance_after ?? 0),
    })),
  };
}

// ---------------------------------------------------------------------------
// Phase 8: Customer Withdrawals
// ---------------------------------------------------------------------------

export async function createCustomerWithdrawal(
  payload: CustomerWithdrawalCreateRequest
): Promise<CustomerWithdrawalItem> {
  return request<CustomerWithdrawalItem>("/me/withdrawals", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getCustomerWithdrawals(
  page: number = 1,
  pageSize: number = 20,
  status?: string
): Promise<CustomerWithdrawalsResponse> {
  return request<CustomerWithdrawalsResponse>(
    "/me/withdrawals",
    {},
    { page, page_size: pageSize, status: status || undefined }
  );
}

export async function getCustomerWithdrawalDetail(
  id: number
): Promise<CustomerWithdrawalItem> {
  return request<CustomerWithdrawalItem>(`/me/withdrawals/${id}`);
}

export async function cancelCustomerWithdrawal(
  id: number
): Promise<CustomerWithdrawalItem> {
  return request<CustomerWithdrawalItem>(`/me/withdrawals/${id}/cancel`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// Phase 8: Dedicated Customer Ticket Ledger
// ---------------------------------------------------------------------------

export async function getCustomerTicketBalance(): Promise<CustomerTicketBalanceResponse> {
  return request<CustomerTicketBalanceResponse>("/me/tickets");
}

export async function getCustomerTicketHistory(
  limit: number = 20,
  offset: number = 0
): Promise<CustomerTicketHistoryResponse> {
  return request<CustomerTicketHistoryResponse>(
    "/me/tickets/history",
    {},
    { limit, offset }
  );
}

// ---------------------------------------------------------------------------
// Phase 8: Luck Events & Arena
// ---------------------------------------------------------------------------

export async function getMarketLuckEvents(): Promise<LuckEventListItem[]> {
  return request<LuckEventListItem[]>("/luck-events");
}

export async function getMarketLuckEventDetail(
  eventId: number
): Promise<LuckEventDetail> {
  return request<LuckEventDetail>(`/luck-events/${eventId}`);
}

export async function playMarketLuckEvent(
  eventId: number,
  payload: LuckPlayRequest
): Promise<LuckPlayResponse> {
  return request<LuckPlayResponse>(`/luck-events/${eventId}/play`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// Wallet Deposits via Payment Gateway (Sha7nawy)
// ---------------------------------------------------------------------------

export async function createCustomerDeposit(
  payload: CustomerDepositCreateRequest
): Promise<CustomerDepositItem> {
  return request<CustomerDepositItem>("/me/wallet/deposits", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getCustomerDeposits(
  page: number = 1,
  pageSize: number = 20,
  status?: string
): Promise<CustomerDepositsResponse> {
  return request<CustomerDepositsResponse>(
    "/me/wallet/deposits",
    {},
    { page, page_size: pageSize, status: status || undefined }
  );
}

export async function getCustomerDepositDetail(
  id: number
): Promise<CustomerDepositItem> {
  return request<CustomerDepositItem>(`/me/wallet/deposits/${id}`);
}

export async function cancelCustomerDeposit(
  id: number
): Promise<CustomerDepositItem> {
  return request<CustomerDepositItem>(`/me/wallet/deposits/${id}/cancel`, {
    method: "POST",
  });
}

export async function refreshCustomerDeposit(
  id: number
): Promise<CustomerDepositItem> {
  return request<CustomerDepositItem>(`/me/wallet/deposits/${id}/refresh`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// GAP-14: Luck attempt history (GET /me/luck-events/attempts)
// ---------------------------------------------------------------------------

export async function getLuckAttemptHistory(
  page: number = 1,
  pageSize: number = 20
): Promise<LuckAttemptHistoryResponse> {
  return request<LuckAttemptHistoryResponse>(
    "/me/luck-events/attempts",
    {},
    { page, page_size: pageSize }
  );
}

// ---------------------------------------------------------------------------
// Customer Promotional Campaigns (Events Hub -> Campaigns)
// ---------------------------------------------------------------------------

export async function getMarketActiveCampaign(): Promise<CustomerActiveCampaignResponse> {
  return request<CustomerActiveCampaignResponse>("/campaigns/active");
}

export async function getMarketCampaignHistory(
  page: number = 1,
  pageSize: number = 10
): Promise<CustomerCampaignHistoryResponse> {
  return request<CustomerCampaignHistoryResponse>(
    "/campaigns/history",
    {},
    { page, page_size: pageSize }
  );
}

export async function getMarketCampaignDetail(
  campaignId: number
): Promise<CustomerCampaignDetail> {
  return request<CustomerCampaignDetail>(`/campaigns/${campaignId}`);
}
