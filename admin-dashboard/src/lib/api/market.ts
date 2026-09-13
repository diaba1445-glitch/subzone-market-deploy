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
  if (cachedCustomerToken) return cachedCustomerToken;
  if (typeof window !== "undefined") {
    cachedCustomerToken = localStorage.getItem("subzone_customer_token");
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
