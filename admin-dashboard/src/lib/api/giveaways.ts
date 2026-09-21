import { apiClient } from "./client";
import {
  AdminGiveawayDetail,
  AdminGiveawayListItem,
  AdminGiveawayWinnerItem,
  AdminGiveawayTicketsResponse,
} from "@/types/models";
import { PaginatedResponse } from "@/types/api";

export interface ListGiveawaysParams {
  page?: number;
  page_size?: number;
  status?: string;
}

export async function getGiveaways(params: ListGiveawaysParams = {}): Promise<PaginatedResponse<AdminGiveawayListItem>> {
  return apiClient<PaginatedResponse<AdminGiveawayListItem>>("/api/v1/admin/giveaways", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getGiveaway(id: number): Promise<AdminGiveawayDetail> {
  return apiClient<AdminGiveawayDetail>(`/api/v1/admin/giveaways/${id}`, {
    method: "GET",
  });
}

export interface CreateGiveawayPayload {
  name: string;
  prize_type?: string;
  product_id?: number | null;
  winner_message?: string | null;
  auto_broadcast_winners?: boolean;
  ticket_count: number;
  winner_count: number;
  description?: string;
  starts_at?: string;
  ends_at?: string;
}

export async function createGiveaway(payload: CreateGiveawayPayload): Promise<AdminGiveawayDetail> {
  return apiClient<AdminGiveawayDetail>("/api/v1/admin/giveaways", {
    method: "POST",
    body: payload,
  });
}

export async function patchGiveawayLifecycle(
  id: number,
  payload: { action: string; starts_at?: string }
): Promise<AdminGiveawayDetail> {
  return apiClient<AdminGiveawayDetail>(`/api/v1/admin/giveaways/${id}`, {
    method: "PATCH",
    body: payload,
  });
}

export async function getGiveawayWinners(id: number): Promise<{ giveaway_id: number; winners: AdminGiveawayWinnerItem[]; total: number }> {
  return apiClient<{ giveaway_id: number; winners: AdminGiveawayWinnerItem[]; total: number }>(`/api/v1/admin/giveaways/${id}/winners`, {
    method: "GET",
  });
}

export async function getGiveawayTickets(id: number): Promise<AdminGiveawayTicketsResponse> {
  return apiClient<AdminGiveawayTicketsResponse>(`/api/v1/admin/giveaways/${id}/tickets`, {
    method: "GET",
  });
}

export async function updateGiveawayCooldowns(
  id: number,
  payload: { cooldown_seconds?: number; bonus_cooldown_seconds?: number }
): Promise<AdminGiveawayDetail> {
  return apiClient<AdminGiveawayDetail>(`/api/v1/admin/giveaways/${id}/cooldowns`, {
    method: "PATCH",
    body: payload,
  });
}

// ---------------------------------------------------------------------------
// Giveaway Notification Settings
// ---------------------------------------------------------------------------

import {
  GiveawayNotificationSettings,
  GiveawayNotificationSettingsUpdateRequest,
} from "@/types/models";

export async function getGiveawayNotificationSettings(): Promise<GiveawayNotificationSettings> {
  return apiClient<GiveawayNotificationSettings>(
    "/api/v1/admin/giveaways/notifications/settings",
    { method: "GET" }
  );
}

export async function updateGiveawayNotificationSettings(
  payload: GiveawayNotificationSettingsUpdateRequest
): Promise<GiveawayNotificationSettings> {
  return apiClient<GiveawayNotificationSettings>(
    "/api/v1/admin/giveaways/notifications/settings",
    { method: "PATCH", body: payload }
  );
}

// ---------------------------------------------------------------------------
// Giveaway Attempt Notification Settings
// ---------------------------------------------------------------------------

import {
  GiveawayAttemptNotificationSettings,
  GiveawayAttemptNotificationSettingsUpdateRequest,
} from "@/types/models";

export async function getGiveawayAttemptNotificationSettings(): Promise<GiveawayAttemptNotificationSettings> {
  return apiClient<GiveawayAttemptNotificationSettings>(
    "/api/v1/admin/giveaways/attempt-notifications/settings",
    { method: "GET" }
  );
}

export async function updateGiveawayAttemptNotificationSettings(
  payload: GiveawayAttemptNotificationSettingsUpdateRequest
): Promise<GiveawayAttemptNotificationSettings> {
  return apiClient<GiveawayAttemptNotificationSettings>(
    "/api/v1/admin/giveaways/attempt-notifications/settings",
    { method: "PATCH", body: payload }
  );
}

export async function syncGiveawayAttemptNotificationTopic(): Promise<GiveawayAttemptNotificationSettings> {
  return apiClient<GiveawayAttemptNotificationSettings>(
    "/api/v1/admin/giveaways/attempt-notifications/sync-topic",
    { method: "POST" }
  );
}
