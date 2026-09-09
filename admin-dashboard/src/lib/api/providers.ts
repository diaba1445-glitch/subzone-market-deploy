import { apiClient } from "./client";
import { Provider, ProviderWalletsResponse } from "@/types/models";

export async function getProviders(): Promise<Provider[]> {
  return apiClient<Provider[]>("/api/v1/admin/providers", {
    method: "GET",
  });
}

export async function getProviderWallets(forceRefresh: boolean = false): Promise<ProviderWalletsResponse> {
  const url = forceRefresh
    ? "/api/v1/admin/providers/wallets?force_refresh=true"
    : "/api/v1/admin/providers/wallets";
  return apiClient<ProviderWalletsResponse>(url, {
    method: "GET",
  });
}
