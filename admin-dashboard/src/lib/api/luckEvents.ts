import { apiClient } from "./client";

export interface LuckEventItem {
  id: number;
  name: string;
  description: string | null;
  status: "DRAFT" | "ACTIVE" | "PAUSED" | "EXHAUSTED" | "COMPLETED" | "ARCHIVED" | string;
  ticket_cost: number;
  prize_amount: string | number;
  currency: string;
  win_probability_basis_points: number;
  budget_cap: string | number;
  distributed_budget: string | number;
  remaining_budget: string | number;
  max_winners: number | null;
  winners_count: number;
  remaining_capacity: number | null;
  has_attempts: boolean;
  starts_at: string | null;
  ends_at: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export type LuckEventDetail = LuckEventItem;

export interface LuckEventListResponse {
  items: LuckEventItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface LuckEventAttemptItem {
  id: number;
  attempt_id: string;
  customer_id: number;
  is_win: boolean;
  prize_credited: string | number;
  tickets_burned: number;
  currency: string;
  ticket_id: number;
  wallet_tx_id: number | null;
  rng_roll: number | null;
  threshold: number | null;
  created_at: string;
}

export interface LuckEventAttemptsListResponse {
  items: LuckEventAttemptItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface LuckEventStatistics {
  event_id: number;
  total_attempts: number;
  unique_players: number;
  winning_attempts: number;
  losing_attempts: number;
  total_tickets_burned: number;
  total_prize_credited: string | number;
  actual_win_rate: number | null;
  expected_win_rate: number | null;
  budget_burn_rate: number;
  winner_capacity_utilization: number | null;
}

export interface LuckInvariantResult {
  invariant_number: number;
  name: string;
  passed: boolean;
  details: string;
  expected?: unknown;
  actual?: unknown;
}

export interface LuckEventReconciliationReport {
  event_id: number;
  is_valid: boolean;
  total_attempts: number;
  winning_attempts: number;
  losing_attempts: number;
  reconciled_at: string;
  errors: string[];
  checks: LuckInvariantResult[];
}

export interface LuckEventCreateRequest {
  name: string;
  ticket_cost: number;
  prize_amount: number | string;
  budget_cap: number | string;
  win_probability_basis_points: number;
  currency?: string;
  max_winners?: number | null;
  starts_at?: string | null;
  ends_at?: string | null;
  description?: string | null;
  metadata?: Record<string, unknown> | null;
}

export interface LuckEventPatchRequest {
  expected_updated_at: string;
  name?: string | null;
  description?: string | null;
  metadata?: Record<string, unknown> | null;
  ticket_cost?: number | null;
  prize_amount?: number | string | null;
  currency?: string | null;
  win_probability_basis_points?: number | null;
  budget_cap?: number | string | null;
  max_winners?: number | null;
  starts_at?: string | null;
  ends_at?: string | null;
}

export async function listLuckEvents(params?: {
  status?: string;
  search?: string;
  page?: number;
  page_size?: number;
}): Promise<LuckEventListResponse> {
  return apiClient<LuckEventListResponse>("/api/v1/admin/luck-events", {
    method: "GET",
    params: {
      status: params?.status,
      search: params?.search,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    },
  });
}

export async function getLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}`, {
    method: "GET",
  });
}

export async function createLuckEvent(data: LuckEventCreateRequest): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>("/api/v1/admin/luck-events", {
    method: "POST",
    body: data,
  });
}

export async function patchLuckEvent(id: number, data: LuckEventPatchRequest): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}`, {
    method: "PATCH",
    body: data,
  });
}

export async function activateLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}/activate`, {
    method: "POST",
  });
}

export async function pauseLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}/pause`, {
    method: "POST",
  });
}

export async function resumeLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}/resume`, {
    method: "POST",
  });
}

export async function completeLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}/complete`, {
    method: "POST",
  });
}

export async function archiveLuckEvent(id: number): Promise<LuckEventDetail> {
  return apiClient<LuckEventDetail>(`/api/v1/admin/luck-events/${id}/archive`, {
    method: "POST",
  });
}

export async function getLuckEventAttempts(
  id: number,
  params?: { page?: number; page_size?: number }
): Promise<LuckEventAttemptsListResponse> {
  return apiClient<LuckEventAttemptsListResponse>(`/api/v1/admin/luck-events/${id}/attempts`, {
    method: "GET",
    params: {
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    },
  });
}

export async function getLuckEventStatistics(id: number): Promise<LuckEventStatistics> {
  return apiClient<LuckEventStatistics>(`/api/v1/admin/luck-events/${id}/statistics`, {
    method: "GET",
  });
}

export async function getLuckEventReconciliation(id: number): Promise<LuckEventReconciliationReport> {
  return apiClient<LuckEventReconciliationReport>(`/api/v1/admin/luck-events/${id}/reconciliation`, {
    method: "GET",
  });
}

// ---------------------------------------------------------------------------
// Luck Event Attempt Notification Settings
// ---------------------------------------------------------------------------

import {
  LuckAttemptNotificationSettings,
  LuckAttemptNotificationSettingsUpdateRequest,
} from "@/types/models";

export async function getLuckAttemptNotificationSettings(): Promise<LuckAttemptNotificationSettings> {
  return apiClient<LuckAttemptNotificationSettings>(
    "/api/v1/admin/luck-events/attempt-notifications/settings",
    { method: "GET" }
  );
}

export async function updateLuckAttemptNotificationSettings(
  payload: LuckAttemptNotificationSettingsUpdateRequest
): Promise<LuckAttemptNotificationSettings> {
  return apiClient<LuckAttemptNotificationSettings>(
    "/api/v1/admin/luck-events/attempt-notifications/settings",
    { method: "PATCH", body: payload }
  );
}

export async function syncLuckAttemptNotificationTopic(): Promise<LuckAttemptNotificationSettings> {
  return apiClient<LuckAttemptNotificationSettings>(
    "/api/v1/admin/luck-events/attempt-notifications/sync-topic",
    { method: "POST" }
  );
}
