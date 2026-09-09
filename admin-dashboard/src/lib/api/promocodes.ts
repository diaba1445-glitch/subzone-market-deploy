import { apiClient } from "./client";
import {
  AdminPromoCodeItem,
  PromoCodeCreateRequest,
  PromoCodeListResponse,
  PromoCodeUpdateRequest,
  PromoCodeUsageResponse,
} from "@/types/models";

export async function listPromoCodes(params?: {
  page?: number;
  page_size?: number;
  search?: string;
  discount_type?: string;
  is_active?: boolean;
}): Promise<PromoCodeListResponse> {
  const query = new URLSearchParams();
  if (params?.page) query.set("page", String(params.page));
  if (params?.page_size) query.set("page_size", String(params.page_size));
  if (params?.search) query.set("search", params.search);
  if (params?.discount_type) query.set("discount_type", params.discount_type);
  if (params?.is_active !== undefined) query.set("is_active", String(params.is_active));

  const qs = query.toString();
  return apiClient<PromoCodeListResponse>(`/api/v1/admin/promocodes${qs ? `?${qs}` : ""}`, {
    method: "GET",
  });
}

export async function createPromoCode(
  data: PromoCodeCreateRequest
): Promise<AdminPromoCodeItem> {
  return apiClient<AdminPromoCodeItem>("/api/v1/admin/promocodes", {
    method: "POST",
    body: data,
  });
}

export async function getPromoCode(id: number): Promise<AdminPromoCodeItem> {
  return apiClient<AdminPromoCodeItem>(`/api/v1/admin/promocodes/${id}`, {
    method: "GET",
  });
}

export async function updatePromoCode(
  id: number,
  data: PromoCodeUpdateRequest
): Promise<AdminPromoCodeItem> {
  return apiClient<AdminPromoCodeItem>(`/api/v1/admin/promocodes/${id}`, {
    method: "PUT",
    body: data,
  });
}

export async function deletePromoCode(
  id: number
): Promise<{ success: boolean; action: string; message: string }> {
  return apiClient<{ success: boolean; action: string; message: string }>(
    `/api/v1/admin/promocodes/${id}`,
    {
      method: "DELETE",
    }
  );
}

export async function getPromoCodeUsages(
  id: number,
  params?: { page?: number; page_size?: number }
): Promise<PromoCodeUsageResponse> {
  const query = new URLSearchParams();
  if (params?.page) query.set("page", String(params.page));
  if (params?.page_size) query.set("page_size", String(params.page_size));

  const qs = query.toString();
  return apiClient<PromoCodeUsageResponse>(
    `/api/v1/admin/promocodes/${id}/usages${qs ? `?${qs}` : ""}`,
    {
      method: "GET",
    }
  );
}
