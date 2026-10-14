import { apiClient } from "./client";

export interface AdminDepositItem {
  id: number;
  internal_deposit_id: string;
  customer_id: number;
  wallet_id: number;
  amount: number | string;
  currency: string;
  status: "PENDING" | "COMPLETED" | "FAILED" | "CANCELLED" | string;
  wallet_method: string;
  wallet_number_last4: string;
  deposit_amount_crypto?: number | string | null;
  crypto_asset?: string | null;
  exchange_rate_snapshot?: number | string | null;
  rate_source?: string | null;
  gateway_transaction_id: string | null;
  gateway_reference: string | null;
  provider_status: string | null;
  failure_reason: string | null;
  wallet_tx_id: number | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface AdminDepositDetail extends AdminDepositItem {
  customer_username: string | null;
  customer_telegram_id: number | null;
}

export interface AdminDepositsListResponse {
  items: AdminDepositItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface DepositFilterParams {
  page?: number;
  page_size?: number;
  status?: string;
  customer_id?: number;
  wallet_method?: string;
}

export async function getDeposits(
  params?: DepositFilterParams
): Promise<AdminDepositsListResponse> {
  return apiClient<AdminDepositsListResponse>("/api/v1/admin/deposits", {
    method: "GET",
    params: {
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
      ...(params?.status ? { status: params.status } : {}),
      ...(params?.customer_id ? { customer_id: params.customer_id } : {}),
      ...(params?.wallet_method ? { wallet_method: params.wallet_method } : {}),
    },
  });
}

export async function getDeposit(id: number): Promise<AdminDepositDetail> {
  return apiClient<AdminDepositDetail>(`/api/v1/admin/deposits/${id}`, {
    method: "GET",
  });
}

export async function completeDeposit(
  id: number,
  reason: string = "Manual completion by admin"
): Promise<AdminDepositItem> {
  return apiClient<AdminDepositItem>(`/api/v1/admin/deposits/${id}/complete`, {
    method: "POST",
    body: { reason },
  });
}

export async function failDeposit(
  id: number,
  reason: string = "Manual failure by admin"
): Promise<AdminDepositItem> {
  return apiClient<AdminDepositItem>(`/api/v1/admin/deposits/${id}/fail`, {
    method: "POST",
    body: { reason },
  });
}
