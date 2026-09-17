import { apiClient } from "./client";
import { CatalogApprovalsCountResponse, CatalogChange } from "@/types/models";

export interface GetCatalogChangesParams {
  provider_id?: number;
  product_id?: number;
  change_type?: string;
  page?: number;
  page_size?: number;
}

export async function getCatalogChanges(
  params?: GetCatalogChangesParams
): Promise<CatalogChange[]> {
  const query = new URLSearchParams();
  if (params?.provider_id !== undefined) query.set("provider_id", String(params.provider_id));
  if (params?.product_id !== undefined) query.set("product_id", String(params.product_id));
  if (params?.change_type) query.set("change_type", params.change_type);
  if (params?.page) query.set("page", String(params.page));
  if (params?.page_size) query.set("page_size", String(params.page_size));

  const qs = query.toString();
  return apiClient<CatalogChange[]>(
    `/api/v1/admin/catalog/changes${qs ? `?${qs}` : ""}`,
    { method: "GET" }
  );
}

export async function getPendingApprovalsCount(
  provider_id?: number
): Promise<CatalogApprovalsCountResponse> {
  const query = provider_id ? `?provider_id=${provider_id}` : "";
  return apiClient<CatalogApprovalsCountResponse>(
    `/api/v1/admin/catalog/changes/count${query}`,
    { method: "GET" }
  );
}

export interface ApproveCatalogChangePayload {
  note?: string;
  customer_price?: number;
  custom_name?: string;
  name?: string;
  category_id?: number;
  store_visible?: boolean;
  description?: string;
  duration?: string;
  delivery_type?: string;
}

export async function approveCatalogChange(
  changeId: number,
  payload?: string | ApproveCatalogChangePayload
): Promise<CatalogChange> {
  const body = typeof payload === "string" ? { note: payload } : (payload || {});
  return apiClient<CatalogChange>(
    `/api/v1/admin/catalog/changes/${changeId}/approve`,
    {
      method: "POST",
      body,
    }
  );
}

export async function rejectCatalogChange(
  changeId: number,
  note?: string
): Promise<CatalogChange> {
  return apiClient<CatalogChange>(
    `/api/v1/admin/catalog/changes/${changeId}/reject`,
    {
      method: "POST",
      body: note ? { note } : {},
    }
  );
}

export async function batchApproveCatalogChanges(
  changeIds: number[],
  note?: string
): Promise<{ approved_count: number; approved_ids: number[]; errors: unknown[] }> {
  return apiClient<{ approved_count: number; approved_ids: number[]; errors: unknown[] }>(
    "/api/v1/admin/catalog/changes/batch-approve",
    {
      method: "POST",
      body: { change_ids: changeIds, note },
    }
  );
}
