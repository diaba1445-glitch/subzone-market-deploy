import { apiClient, fetchCsrfToken } from "./client";
import {
  BroadcastStatsResponse,
  BroadcastResponse,
  BroadcastPreviewResponse,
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
