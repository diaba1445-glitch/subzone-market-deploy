import { apiClient, fetchCsrfToken, invalidateCsrfToken } from "./client";
import { AdminUser, CSRFTokenResponse } from "@/types/models";

export async function login(username: string, password: string): Promise<AdminUser> {
  invalidateCsrfToken();
  const res = await apiClient<AdminUser>("/api/v1/admin/auth/login", {
    method: "POST",
    body: { username, password },
  });
  // Immediately refresh CSRF token for the authenticated session
  await fetchCsrfToken();
  return res;
}

export async function exchangeTelegramTicket(ticket: string): Promise<AdminUser> {
  invalidateCsrfToken();
  const res = await apiClient<AdminUser>("/api/v1/admin/auth/telegram/exchange", {
    method: "POST",
    body: { ticket },
  });
  // Immediately refresh CSRF token for the authenticated session
  await fetchCsrfToken();
  return res;
}


export async function logout(): Promise<{ message: string }> {
  try {
    return await apiClient<{ message: string }>("/api/v1/admin/auth/logout", {
      method: "POST",
    });
  } finally {
    invalidateCsrfToken();
  }
}

export async function getMe(): Promise<AdminUser> {
  return apiClient<AdminUser>("/api/v1/admin/auth/me", {
    method: "GET",
  });
}

export async function getCsrf(): Promise<CSRFTokenResponse> {
  return apiClient<CSRFTokenResponse>("/api/v1/admin/auth/csrf", {
    method: "GET",
  });
}
