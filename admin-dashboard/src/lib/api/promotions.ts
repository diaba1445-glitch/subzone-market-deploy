import { apiClient } from "./client";
import { AdminPromotionsResponse } from "@/types/models";

export async function getPromotions(): Promise<AdminPromotionsResponse> {
  return apiClient<AdminPromotionsResponse>("/api/v1/admin/promotions", {
    method: "GET",
  });
}

export async function updatePromotions(text: string): Promise<AdminPromotionsResponse> {
  return apiClient<AdminPromotionsResponse>("/api/v1/admin/promotions", {
    method: "PUT",
    body: { text },
  });
}

export async function resetPromotions(): Promise<AdminPromotionsResponse> {
  return apiClient<AdminPromotionsResponse>("/api/v1/admin/promotions", {
    method: "DELETE",
  });
}
