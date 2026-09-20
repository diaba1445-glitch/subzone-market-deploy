import { apiClient } from "./client";
import {
  AdminCustomerDetail,
  AdminCustomerListItem,
  AdminCustomerWalletDetail,
  CustomerNotificationSettings,
  CustomerNotificationSettingsUpdateRequest,
} from "@/types/models";
import { PaginatedResponse } from "@/types/api";

export interface ListCustomersParams {
  page?: number;
  page_size?: number;
  search?: string;
  date_from?: string;
  date_to?: string;
  sort_by?: string;
  sort_dir?: string;
}

export async function getCustomers(params: ListCustomersParams = {}): Promise<PaginatedResponse<AdminCustomerListItem>> {
  return apiClient<PaginatedResponse<AdminCustomerListItem>>("/api/v1/admin/customers", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getCustomer(customerId: number): Promise<AdminCustomerDetail> {
  return apiClient<AdminCustomerDetail>(`/api/v1/admin/customers/${customerId}`, {
    method: "GET",
  });
}

export async function getCustomerWallet(customerId: number): Promise<AdminCustomerWalletDetail> {
  return apiClient<AdminCustomerWalletDetail>(`/api/v1/admin/customers/${customerId}/wallet`, {
    method: "GET",
  });
}

// ---------------------------------------------------------------------------
// GAP-07: Superadmin wallet adjustment (credit / debit)
// ---------------------------------------------------------------------------

export interface WalletAdjustmentRequest {
  adjustment_type: "credit" | "debit";
  amount: number;
  reason: string;
  reference?: string | null;
}

export interface WalletAdjustmentResult {
  wallet_id: number;
  customer_id: number;
  adjustment_type: "credit" | "debit";
  amount: number;
  balance_before: number;
  balance_after: number;
  reason: string;
  reference: string | null;
  created_at: string;
}

export async function adminAdjustWallet(
  customerId: number,
  payload: WalletAdjustmentRequest
): Promise<WalletAdjustmentResult> {
  return apiClient<WalletAdjustmentResult>(
    `/api/v1/admin/customers/${customerId}/wallet/adjust`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function getCustomerNotificationSettings(): Promise<CustomerNotificationSettings> {
  return apiClient<CustomerNotificationSettings>(
    "/api/v1/admin/customers/notifications/settings",
    { method: "GET" }
  );
}

export async function updateCustomerNotificationSettings(
  payload: CustomerNotificationSettingsUpdateRequest
): Promise<CustomerNotificationSettings> {
  return apiClient<CustomerNotificationSettings>(
    "/api/v1/admin/customers/notifications/settings",
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export async function syncCustomerNotificationTopic(): Promise<CustomerNotificationSettings> {
  return apiClient<CustomerNotificationSettings>(
    "/api/v1/admin/customers/notifications/sync-topic",
    {
      method: "POST",
    }
  );
}
