import { apiClient } from "./client";
import {
  AdminAnalyticsOverview,
  AdminCustomersAnalyticsResponse,
  AdminProductsAnalyticsResponse,
  AdminSalesResponse,
} from "@/types/models";

export async function getAnalyticsOverview(): Promise<AdminAnalyticsOverview> {
  return apiClient<AdminAnalyticsOverview>("/api/v1/admin/analytics/overview", {
    method: "GET",
  });
}

export async function getSalesAnalytics(params: { date_from?: string; date_to?: string } = {}): Promise<AdminSalesResponse> {
  return apiClient<AdminSalesResponse>("/api/v1/admin/analytics/sales", {
    method: "GET",
    params,
  });
}

export async function getProductsAnalytics(limit = 20): Promise<AdminProductsAnalyticsResponse> {
  return apiClient<AdminProductsAnalyticsResponse>("/api/v1/admin/analytics/products", {
    method: "GET",
    params: { limit },
  });
}

export async function getCustomersAnalytics(params: { date_from?: string; date_to?: string } = {}): Promise<AdminCustomersAnalyticsResponse> {
  return apiClient<AdminCustomersAnalyticsResponse>("/api/v1/admin/analytics/customers", {
    method: "GET",
    params,
  });
}
