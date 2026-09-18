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
} from "@/types/market";

// In the browser, relative paths route through the Next.js BFF proxy at /api/v1/...
const API_BASE = "/api/v1/market";

let cachedCustomerToken: string | null = null;
let cachedInitData: string | null = null;

export function setCustomerAuth(token: string | null, initData: string | null = null) {
  cachedCustomerToken = token;
  if (initData) cachedInitData = initData;
  if (typeof window !== "undefined" && token) {
    localStorage.setItem("subzone_customer_token", token);
  }
}

export function getCustomerToken(): string | null {
  if (typeof window !== "undefined") {
    const token = localStorage.getItem("subzone_customer_token");
    if (token) return token;
  }
  return cachedCustomerToken;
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

  const res = await fetch(url.toString(), {
    ...options,
    headers,
  });

  if (!res.ok) {
    let message = `API request failed with status ${res.status}`;
    try {
      const errJson = await res.json();
      message = errJson.detail || errJson.message || message;
    } catch {
      // ignore
    }
    throw new Error(message);
  }

  return res.json();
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
  return request<CustomerWalletInfo>("/me/wallet");
}

export async function getCustomerWalletHistory(
  page: number = 1,
  pageSize: number = 20
): Promise<CustomerWalletHistoryResponse> {
  return request<CustomerWalletHistoryResponse>("/me/wallet/history", {}, { page, page_size: pageSize });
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

