import { apiClient } from "./client";

export interface AdminWithdrawalListItem {
  id: number;
  internal_withdrawal_id: string;
  customer_id: number;
  wallet_id: number;
  amount: string | number;
  currency: string;
  status: "REQUESTED" | "APPROVED" | "REJECTED" | "PROCESSING" | "PAID" | "FAILED" | "CANCELLED" | string;
  destination_type: "vodafone_cash" | "instapay" | "bank_account" | string;
  destination_account: string; // Masked
  external_payout_reference: string | null;
  processing_claimed_by_admin_id: number | null;
  claim_expires_at: string | null;
  claim_generation: number;
  is_claim_stale: boolean;
  created_at: string;
  updated_at: string;
  terminal_at: string | null;
}

export interface AdminWithdrawalsListResponse {
  items: AdminWithdrawalListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface AdminWithdrawalDetail {
  id: number;
  internal_withdrawal_id: string;
  customer_id: number;
  customer_username: string | null;
  customer_telegram_user_id: number | null;
  wallet_id: number;
  wallet_balance: string | number;
  wallet_locked_balance: string | number;
  amount: string | number;
  currency: string;
  status: "REQUESTED" | "APPROVED" | "REJECTED" | "PROCESSING" | "PAID" | "FAILED" | "CANCELLED" | string;
  destination_type: "vodafone_cash" | "instapay" | "bank_account" | string;
  destination_account: string; // Masked
  external_payout_reference: string | null;
  admin_notes: string | null;
  failure_reason: string | null;
  processed_by_admin_id: number | null;
  processed_by_admin_username: string | null;
  processing_claimed_by_admin_id: number | null;
  processing_claimed_by_admin_username: string | null;
  processing_claimed_at: string | null;
  claim_expires_at: string | null;
  claim_generation: number;
  is_claim_stale: boolean;
  created_at: string;
  updated_at: string;
  approved_at: string | null;
  dispatched_at: string | null;
  paid_at: string | null;
  terminal_at: string | null;
}

export interface RevealDestinationResponse {
  destination_account: string;
}

export async function getWithdrawals(params?: {
  page?: number;
  page_size?: number;
  status?: string;
  customer_id?: number;
  destination_type?: string;
}): Promise<AdminWithdrawalsListResponse> {
  return apiClient<AdminWithdrawalsListResponse>("/api/v1/admin/withdrawals", {
    method: "GET",
    params: {
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
      ...(params?.status ? { status: params.status } : {}),
      ...(params?.customer_id ? { customer_id: params.customer_id } : {}),
      ...(params?.destination_type ? { destination_type: params.destination_type } : {}),
    },
  });
}

export async function getWithdrawal(id: number): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}`, {
    method: "GET",
  });
}

export async function approveWithdrawal(
  id: number,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/approve`, {
    method: "POST",
    body: { expected_updated_at },
  });
}

export async function rejectWithdrawal(
  id: number,
  reason: string,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/reject`, {
    method: "POST",
    body: { reason, expected_updated_at },
  });
}

export async function dispatchWithdrawal(
  id: number,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/dispatch`, {
    method: "POST",
    body: { expected_updated_at },
  });
}

export async function takeoverClaim(
  id: number,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/claim-takeover`, {
    method: "POST",
    body: { expected_updated_at },
  });
}

export async function extendClaimLease(
  id: number,
  caller_generation: number,
  minutes = 30
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/extend-claim-lease`, {
    method: "POST",
    body: { caller_generation, minutes },
  });
}

export async function revealDestination(
  id: number,
  caller_generation: number
): Promise<RevealDestinationResponse> {
  return apiClient<RevealDestinationResponse>(`/api/v1/admin/withdrawals/${id}/reveal-destination`, {
    method: "POST",
    body: { caller_generation },
  });
}

export async function emergencyRevealDestination(
  id: number,
  reason: string
): Promise<RevealDestinationResponse> {
  return apiClient<RevealDestinationResponse>(`/api/v1/admin/withdrawals/${id}/emergency-reveal-destination`, {
    method: "POST",
    body: { reason },
  });
}

export async function settleWithdrawal(
  id: number,
  caller_generation: number,
  external_payout_reference: string,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/settle`, {
    method: "POST",
    body: { caller_generation, external_payout_reference, expected_updated_at },
  });
}

export async function failWithdrawal(
  id: number,
  caller_generation: number,
  failure_reason: string,
  expected_updated_at?: string
): Promise<AdminWithdrawalDetail> {
  return apiClient<AdminWithdrawalDetail>(`/api/v1/admin/withdrawals/${id}/fail`, {
    method: "POST",
    body: { caller_generation, failure_reason, expected_updated_at },
  });
}
