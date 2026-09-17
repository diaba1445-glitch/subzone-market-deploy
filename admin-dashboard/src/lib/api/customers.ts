import { apiClient } from "./client";
import { AdminCustomerDetail, AdminCustomerListItem, AdminCustomerWalletDetail } from "@/types/models";
import { PaginatedResponse } from "@/types/api";

export interface ListCustomersParams {
  page?: number;
  page_size?: number;
  search?: string;
  date_from?: string;
  date_to?: string;
  sort_by?: string;
  sort_dir?: string;
}

export async function getCustomers(params: ListCustomersParams = {}): Promise<PaginatedResponse<AdminCustomerListItem>> {
  return apiClient<PaginatedResponse<AdminCustomerListItem>>("/api/v1/admin/customers", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getCustomer(customerId: number): Promise<AdminCustomerDetail> {
  return apiClient<AdminCustomerDetail>(`/api/v1/admin/customers/${customerId}`, {
    method: "GET",
  });
}

export async function getCustomerWallet(customerId: number): Promise<AdminCustomerWalletDetail> {
  return apiClient<AdminCustomerWalletDetail>(`/api/v1/admin/customers/${customerId}/wallet`, {
    method: "GET",
  });
}

