import { apiClient } from "./client";
import { PricingSettings, ProductPriceBreakdown } from "@/types/models";

export async function getPricingSettings(): Promise<PricingSettings> {
  return apiClient<PricingSettings>("/api/v1/admin/pricing/settings", {
    method: "GET",
  });
}

export interface UpdatePricingSettingsPayload {
  markup_percent?: string | number;
  min_profit_egp?: string | number;
  gateway_fee_percent?: string | number;
  risk_reserve_egp?: string | number;
  manual_usd_to_egp_rate?: string | number | null;
  rate_mode?: "MANUAL" | "AUTO_LIVE" | string;
  admin_spread_egp?: string | number | null;
}

export interface PaymentMethodsSettingsPayload {
  sha7nawy_enabled?: boolean;
  cryptobot_enabled?: boolean;
}

export type PaymentMethodsSettingsResponse = Pick<
  PricingSettings,
  | "sha7nawy_enabled"
  | "sha7nawy_configured"
  | "sha7nawy_active"
  | "cryptobot_enabled"
  | "cryptobot_configured"
  | "cryptobot_active"
  | "cryptobot_master_enabled"
  | "cryptobot_network"
> & { updated_at: string | null; updated_by: string | null };

export async function updatePaymentMethodSettings(payload: PaymentMethodsSettingsPayload): Promise<PaymentMethodsSettingsResponse> {
  return apiClient<PaymentMethodsSettingsResponse>("/api/v1/admin/pricing/settings/payment-methods", {
    method: "PATCH",
    body: payload,
  });
}

export async function updatePricingSettings(payload: UpdatePricingSettingsPayload): Promise<PricingSettings> {
  return apiClient<PricingSettings>("/api/v1/admin/pricing/settings", {
    method: "PATCH",
    body: payload,
  });
}

export async function refreshPricingFx(): Promise<PricingSettings> {
  return apiClient<PricingSettings>("/api/v1/admin/pricing/settings/refresh-fx", {
    method: "POST",
  });
}

export async function resetPricingSettings(): Promise<PricingSettings> {
  return apiClient<PricingSettings>("/api/v1/admin/pricing/settings/reset", {
    method: "POST",
  });
}

export async function getProductPricing(productId: number): Promise<ProductPriceBreakdown> {
  return apiClient<ProductPriceBreakdown>(`/api/v1/admin/pricing/products/${productId}`, {
    method: "GET",
  });
}

export async function setProductPriceOverride(
  productId: number,
  payload: { override_price_egp: string | number | null }
): Promise<ProductPriceBreakdown> {
  return apiClient<ProductPriceBreakdown>(`/api/v1/admin/pricing/products/${productId}`, {
    method: "PATCH",
    body: payload,
  });
}

