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
  is_blocked?: boolean;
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
  idempotency_key?: string | null;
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

export interface BackendWalletAdjustmentResponse {
  wallet_id: number;
  customer_id: number;
  transaction_id: number;
  amount: string | number;
  new_balance: string | number;
  currency: string;
  adjustment_type: string;
  reason: string;
  adjusted_at: string;
}

export async function creditCustomerWallet(
  walletId: number,
  payload: { amount: number; reason: string; idempotency_key?: string | null }
): Promise<BackendWalletAdjustmentResponse> {
  return apiClient<BackendWalletAdjustmentResponse>(`/api/v1/admin/wallets/${walletId}/credit`, {
    method: "POST",
    body: {
      amount: payload.amount,
      reason: payload.reason.trim(),
      ...(payload.idempotency_key ? { idempotency_key: payload.idempotency_key } : {}),
    },
  });
}

export async function debitCustomerWallet(
  walletId: number,
  payload: { amount: number; reason: string; idempotency_key?: string | null }
): Promise<BackendWalletAdjustmentResponse> {
  return apiClient<BackendWalletAdjustmentResponse>(`/api/v1/admin/wallets/${walletId}/debit`, {
    method: "POST",
    body: {
      amount: payload.amount,
      reason: payload.reason.trim(),
      ...(payload.idempotency_key ? { idempotency_key: payload.idempotency_key } : {}),
    },
  });
}

export async function adminAdjustWallet(
  customerId: number,
  payload: WalletAdjustmentRequest,
  walletId?: number
): Promise<WalletAdjustmentResult> {
  let targetWalletId = walletId;
  if (!targetWalletId) {
    const walletDetail = await getCustomerWallet(customerId);
    targetWalletId = walletDetail?.wallet?.id;
  }

  if (!targetWalletId) {
    throw new Error("Customer does not have an active wallet to adjust.");
  }

  const endpointAction = payload.adjustment_type === "credit" ? "credit" : "debit";
  const body = {
    amount: payload.amount,
    reason: payload.reason.trim(),
    ...(payload.idempotency_key ? { idempotency_key: payload.idempotency_key } : {}),
  };

  const res = endpointAction === "credit"
    ? await creditCustomerWallet(targetWalletId, body)
    : await debitCustomerWallet(targetWalletId, body);

  const numAmount = Number(res.amount);
  const numNewBalance = Number(res.new_balance);
  const numBefore = payload.adjustment_type === "credit"
    ? numNewBalance - numAmount
    : numNewBalance + numAmount;

  return {
    wallet_id: res.wallet_id,
    customer_id: res.customer_id,
    adjustment_type: payload.adjustment_type,
    amount: numAmount,
    balance_before: numBefore,
    balance_after: numNewBalance,
    reason: res.reason,
    reference: String(res.transaction_id),
    created_at: res.adjusted_at,
  };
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

export interface SendCustomerMessageResponse {
  success: boolean;
  customer_id: number;
  telegram_user_id: number;
  sent_at: string;
}

export async function sendCustomerDirectMessage(
  customerId: number,
  message: string
): Promise<SendCustomerMessageResponse> {
  return apiClient<SendCustomerMessageResponse>(
    `/api/v1/admin/customers/${customerId}/message`,
    {
      method: "POST",
      body: { message },
    }
  );
}

