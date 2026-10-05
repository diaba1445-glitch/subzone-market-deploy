import { apiClient, fetchCsrfToken } from "./client";
import {
  BroadcastStatsResponse,
  BroadcastResponse,
  BroadcastPreviewResponse,
  BroadcastPreset,
  BroadcastPresetUpdateRequest,
  BroadcastDraft,
  BroadcastDraftUpdateRequest,
  BroadcastDraftsCountResponse,
  BroadcastDraftsListResponse,
  NewUserWelcomeConfig,
  NewUserWelcomeUpdateRequest,
  NewUserWelcomeTestResponse,
} from "@/types/models";

export async function getBroadcastStats(): Promise<BroadcastStatsResponse> {
  return apiClient<BroadcastStatsResponse>("/api/v1/admin/broadcast/stats", {
    method: "GET",
  });
}

export async function previewBroadcast(formData: FormData): Promise<BroadcastPreviewResponse> {
  const csrf = await fetchCsrfToken();
  const res = await fetch("/api/v1/admin/broadcast/preview", {
    method: "POST",
    headers: {
      "X-CSRF-Token": csrf,
    },
    body: formData,
    credentials: "include",
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Preview failed: ${res.statusText}`);
  }

  return res.json();
}

export async function sendBroadcast(formData: FormData): Promise<BroadcastResponse> {
  const csrf = await fetchCsrfToken();
  const res = await fetch("/api/v1/admin/broadcast", {
    method: "POST",
    headers: {
      "X-CSRF-Token": csrf,
    },
    body: formData,
    credentials: "include",
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Broadcast failed: ${res.statusText}`);
  }

  return res.json();
}

// ----------------------------------------------------------------------------
// Drafts API
// ----------------------------------------------------------------------------

export async function getPendingDraftsCount(): Promise<BroadcastDraftsCountResponse> {
  return apiClient<BroadcastDraftsCountResponse>("/api/v1/admin/broadcast/drafts/count", {
    method: "GET",
  });
}

export async function getBroadcastDrafts(params?: {
  status?: string;
  event_type?: string;
  page?: number;
  page_size?: number;
}): Promise<BroadcastDraftsListResponse> {
  const q = new URLSearchParams();
  if (params?.status) q.set("status", params.status);
  if (params?.event_type) q.set("event_type", params.event_type);
  if (params?.page) q.set("page", String(params.page));
  if (params?.page_size) q.set("page_size", String(params.page_size));

  const queryStr = q.toString() ? `?${q.toString()}` : "";
  return apiClient<BroadcastDraftsListResponse>(`/api/v1/admin/broadcast/drafts${queryStr}`, {
    method: "GET",
  });
}

export async function getBroadcastDraft(id: number): Promise<BroadcastDraft> {
  return apiClient<BroadcastDraft>(`/api/v1/admin/broadcast/drafts/${id}`, {
    method: "GET",
  });
}

export async function updateBroadcastDraft(
  id: number,
  body: BroadcastDraftUpdateRequest
): Promise<BroadcastDraft> {
  return apiClient<BroadcastDraft>(`/api/v1/admin/broadcast/drafts/${id}`, {
    method: "PATCH",
    body,
  });
}

export async function refreshBroadcastDraft(id: number): Promise<BroadcastDraft> {
  return apiClient<BroadcastDraft>(`/api/v1/admin/broadcast/drafts/${id}/refresh`, {
    method: "POST",
  });
}

export async function refreshAllBroadcastDrafts(): Promise<{ refreshed_count: number }> {
  return apiClient<{ refreshed_count: number }>("/api/v1/admin/broadcast/drafts/refresh-all", {
    method: "POST",
  });
}

export async function previewBroadcastDraft(id: number): Promise<BroadcastPreviewResponse> {
  return apiClient<BroadcastPreviewResponse>(`/api/v1/admin/broadcast/drafts/${id}/preview`, {
    method: "POST",
  });
}

export async function approveBroadcastDraft(id: number): Promise<BroadcastResponse> {
  return apiClient<BroadcastResponse>(`/api/v1/admin/broadcast/drafts/${id}/approve`, {
    method: "POST",
  });
}

export async function dismissBroadcastDraft(id: number): Promise<BroadcastDraft> {
  return apiClient<BroadcastDraft>(`/api/v1/admin/broadcast/drafts/${id}/dismiss`, {
    method: "POST",
  });
}

// ----------------------------------------------------------------------------
// Presets API
// ----------------------------------------------------------------------------

export async function getBroadcastPresets(): Promise<BroadcastPreset[]> {
  return apiClient<BroadcastPreset[]>("/api/v1/admin/broadcast/presets", {
    method: "GET",
  });
}

export async function updateBroadcastPreset(
  eventType: string,
  body: BroadcastPresetUpdateRequest
): Promise<BroadcastPreset> {
  return apiClient<BroadcastPreset>(`/api/v1/admin/broadcast/presets/${eventType}`, {
    method: "PUT",
    body,
  });
}

export async function resetBroadcastPreset(eventType: string): Promise<BroadcastPreset> {
  return apiClient<BroadcastPreset>(`/api/v1/admin/broadcast/presets/${eventType}/reset`, {
    method: "POST",
  });
}

// ----------------------------------------------------------------------------
// New User Welcome API
// ----------------------------------------------------------------------------

export async function getNewUserWelcomeConfig(): Promise<NewUserWelcomeConfig> {
  return apiClient<NewUserWelcomeConfig>("/api/v1/admin/broadcast/welcome", {
    method: "GET",
  });
}

export async function updateNewUserWelcomeConfig(
  body: NewUserWelcomeUpdateRequest
): Promise<NewUserWelcomeConfig> {
  return apiClient<NewUserWelcomeConfig>("/api/v1/admin/broadcast/welcome", {
    method: "PUT",
    body,
  });
}

export async function sendNewUserWelcomeTest(): Promise<NewUserWelcomeTestResponse> {
  return apiClient<NewUserWelcomeTestResponse>("/api/v1/admin/broadcast/welcome/test", {
    method: "POST",
  });
}

export async function resetNewUserWelcomeConfig(): Promise<NewUserWelcomeConfig> {
  return apiClient<NewUserWelcomeConfig>("/api/v1/admin/broadcast/welcome/reset", {
    method: "POST",
  });
}

// ----------------------------------------------------------------------------
// Bot Navigation Destinations API
// ----------------------------------------------------------------------------

export interface BroadcastButtonDestination {
  id: string;
  label_ar: string;
  label_en: string;
  url: string;
  description: string;
}

export interface BroadcastDestinationsResponse {
  bot_username: string;
  miniapp_url: string | null;
  support_url: string | null;
  destinations: BroadcastButtonDestination[];
}

export async function getBroadcastDestinations(): Promise<BroadcastDestinationsResponse> {
  return apiClient<BroadcastDestinationsResponse>("/api/v1/admin/broadcast/destinations", {
    method: "GET",
  });
}


