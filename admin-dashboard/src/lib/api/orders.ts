import { apiClient } from "./client";
import { AdminOrderDetail, AdminOrderListItem, AdminOrderPatchResponse } from "@/types/models";
import { PaginatedResponse } from "@/types/api";

export interface ListOrdersParams {
  page?: number;
  page_size?: number;
  status?: string;
  product_id?: number;
  date_from?: string;
  date_to?: string;
  search?: string;
  sort_by?: string;
  sort_dir?: string;
}

export async function getOrders(params: ListOrdersParams = {}): Promise<PaginatedResponse<AdminOrderListItem>> {
  return apiClient<PaginatedResponse<AdminOrderListItem>>("/api/v1/admin/orders", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getOrder(orderId: number): Promise<AdminOrderDetail> {
  return apiClient<AdminOrderDetail>(`/api/v1/admin/orders/${orderId}`, {
    method: "GET",
  });
}

export async function transitionOrder(
  orderId: number,
  payload: { status: string; reason: string; failure_reason?: string }
): Promise<AdminOrderPatchResponse> {
  return apiClient<AdminOrderPatchResponse>(`/api/v1/admin/orders/${orderId}`, {
    method: "PATCH",
    body: payload,
  });
}
