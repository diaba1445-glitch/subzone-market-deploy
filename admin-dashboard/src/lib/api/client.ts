export { ApiError } from "@/types/api";
import { ApiError } from "@/types/api";

// In the browser, use relative path ("") so all requests route through the Next.js
// BFF proxy at /api/v1/..., ensuring first-party cookie handling in Telegram WebApp
// (iOS WKWebView / Android WebView) and Safari ITP.
// On the server (SSR), fall back to BACKEND_INTERNAL_URL or NEXT_PUBLIC_API_BASE_URL.
const API_BASE_URL =
  typeof window !== "undefined"
    ? ""
    : (process.env.BACKEND_INTERNAL_URL ||
       process.env.NEXT_PUBLIC_API_BASE_URL ||
       "http://localhost:8000");

let cachedCsrfToken: string | null = null;

export function invalidateCsrfToken(): void {
  cachedCsrfToken = null;
}

export function getCsrfFromCookie(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|;\s*)subzone_csrf_token=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
}

export async function fetchCsrfToken(): Promise<string> {
  const cookieToken = getCsrfFromCookie();
  if (cookieToken) {
    cachedCsrfToken = cookieToken;
    return cookieToken;
  }
  try {
    const res = await fetch(`${API_BASE_URL}/api/v1/admin/auth/csrf`, {
      method: "GET",
      credentials: "include",
    });
    if (res.ok) {
      const text = await res.text();
      if (text) {
        try {
          const data = JSON.parse(text);
          if (data?.csrf_token) {
            cachedCsrfToken = data.csrf_token;
            return data.csrf_token;
          }
        } catch {
          // ignore non-json
        }
      }
    }
  } catch (err) {
    console.warn("Failed to fetch initial CSRF token:", err);
  }
  return cachedCsrfToken || "";
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  params?: Record<string, string | number | boolean | null | undefined>;
  _isCsrfRetry?: boolean;
}

export async function apiClient<T>(endpoint: string, options: RequestOptions = {}): Promise<T> {
  const { body, params, headers: customHeaders, _isCsrfRetry = false, ...fetchOpts } = options;

  let url = endpoint.startsWith("http") ? endpoint : `${API_BASE_URL}${endpoint}`;

  if (params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== null && value !== undefined && value !== "") {
        query.set(key, String(value));
      }
    }
    const qs = query.toString();
    if (qs) {
      url += (url.includes("?") ? "&" : "?") + qs;
    }
  }

  const method = (fetchOpts.method || "GET").toUpperCase();
  const headers = new Headers(customHeaders);

  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  // Mutating requests require CSRF token
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfFromCookie() || cachedCsrfToken || (await fetchCsrfToken());
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const response = await fetch(url, {
    ...fetchOpts,
    method,
    headers,
    credentials: "include", // Essential for HttpOnly session cookie transmission
    body:
      body !== undefined
        ? body instanceof FormData || typeof body === "string"
          ? body
          : JSON.stringify(body)
        : undefined,
  });

  // Check if response set/updated CSRF token in cookies
  const newCsrf = getCsrfFromCookie();
  if (newCsrf) {
    cachedCsrfToken = newCsrf;
  }

  // Safe response parsing handling JSON, empty text, and non-JSON error bodies
  let data: unknown = null;
  const rawText = await response.text();
  if (rawText && rawText.trim()) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = { detail: rawText };
    }
  }

  if (!response.ok) {
    let message = "An error occurred";
    let code: string | undefined;

    if (data && typeof data === "object") {
      const detail = (data as { detail?: unknown }).detail;
      if (typeof detail === "string") {
        message = detail;
      } else if (typeof detail === "object" && detail !== null) {
        const d = detail as { message?: string; code?: string };
        if (d.message) message = d.message;
        if (d.code) code = d.code;
      } else if (Array.isArray(detail)) {
        // FastAPI validation errors
        message = detail.map((err: { msg?: string; loc?: string[] }) => err.msg || "Invalid input").join(", ");
      }
    } else {
      if (response.status === 401) message = "Your session has expired. Please sign in again.";
      else if (response.status === 403) message = "You do not have permission to perform this action.";
      else if (response.status === 429) message = "Too many requests. Please wait a moment and try again.";
      else if (response.status >= 500) message = "Internal operational error. Please try again later.";
    }

    // Transparent single retry on CSRF desynchronization
    if (
      response.status === 403 &&
      !_isCsrfRetry &&
      (message.toLowerCase().includes("csrf") || (code && code.toLowerCase().includes("csrf")))
    ) {
      invalidateCsrfToken();
      const freshCsrf = await fetchCsrfToken();
      if (freshCsrf) {
        return apiClient<T>(endpoint, {
          ...options,
          _isCsrfRetry: true,
        });
      }
    }

    throw new ApiError(response.status, message, data, code);
  }

  return data as T;
}
