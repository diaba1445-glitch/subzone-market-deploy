import { apiClient } from "./client";
import {
  AdminProductDetail,
  AdminProductListItem,
  MergeProductsPayload,
  ProductRoutingDetail,
  UpdateProductRoutingPayload,
  UnmergeProductResponse,
} from "@/types/models";
import { PaginatedResponse } from "@/types/api";

export interface ListProductsParams {
  page?: number;
  page_size?: number;
  category_id?: number;
  provider_id?: number;
  is_active?: boolean;
  availability?: boolean;
  purchasable_only?: boolean;
  store_visible?: boolean;
  is_featured?: boolean;
  has_pending_approval?: boolean;
  search?: string;
  sort_by?: string;
  sort_dir?: string;
}

export async function getProducts(params: ListProductsParams = {}): Promise<PaginatedResponse<AdminProductListItem>> {
  return apiClient<PaginatedResponse<AdminProductListItem>>("/api/v1/admin/products", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getProduct(id: number): Promise<AdminProductDetail> {
  return apiClient<AdminProductDetail>(`/api/v1/admin/products/${id}`, {
    method: "GET",
  });
}

export interface CreateProductPayload {
  name: string;
  custom_name?: string | null;
  provider_id?: number | null;
  category_id?: number | null;
  supplier_product_id?: string | null;
  supplier_cost: string | number;
  customer_price: string | number;
  currency?: string;
  store_visible?: boolean;
  is_active?: boolean;
  description?: string | null;
  duration?: string | null;
  delivery_type?: string | null;
  purchase_mode?: "DIRECT" | "SUPPORT_ASSISTED";
  support_purchase_status?: "AVAILABLE" | "SOLD_OUT";
  fulfillment_source?: "SUPPLIER" | "OWN_STOCK";
  own_stock_delivery_template?: string | null;
  broadcast_image_url?: string | null;
  is_featured?: boolean;
  stock_override?: number | null;
  original_price?: string | number | null;
}

export async function createProduct(payload: CreateProductPayload): Promise<AdminProductDetail> {
  return apiClient<AdminProductDetail>("/api/v1/admin/products", {
    method: "POST",
    body: payload,
  });
}

export interface UpdateProductPayload {
  custom_name?: string | null;
  reset_custom_name?: boolean;
  category_id?: number | null;
  store_visible?: boolean;
  is_active?: boolean;
  display_order?: number;
  description?: string | null;
  purchase_mode?: "DIRECT" | "SUPPORT_ASSISTED";
  support_purchase_status?: "AVAILABLE" | "SOLD_OUT";
  fulfillment_source?: "SUPPLIER" | "OWN_STOCK";
  own_stock_delivery_template?: string | null;
  broadcast_image_url?: string | null;
  is_featured?: boolean;
  stock_override?: number | null;
  original_price?: string | number | null;
  clear_original_price?: boolean;
}

export async function updateProduct(id: number, payload: UpdateProductPayload): Promise<AdminProductDetail> {
  return apiClient<AdminProductDetail>(`/api/v1/admin/products/${id}`, {
    method: "PATCH",
    body: payload,
  });
}

export async function archiveProduct(id: number): Promise<void> {
  return apiClient<void>(`/api/v1/admin/products/${id}`, {
    method: "DELETE",
  });
}

export async function reorderProducts(items: { id: number; display_order: number }[]): Promise<{ updated: number }> {
  return apiClient<{ updated: number }>("/api/v1/admin/products/reorder", {
    method: "PATCH",
    body: { items },
  });
}

export interface SingleReorderResponse {
  product_id: number;
  new_position: number;
  display_order: number;
  total_items: number;
}

export async function reorderProductPosition(
  productId: number,
  newPosition: number,
  providerId?: number
): Promise<SingleReorderResponse> {
  return apiClient<SingleReorderResponse>(`/api/v1/admin/products/${productId}/reorder`, {
    method: "PATCH",
    body: { new_position: newPosition, provider_id: providerId },
  });
}

// ----------------------------------------------------------------------------
// Product Grouping & Waterfall Routing APIs (Phase 4)
// ----------------------------------------------------------------------------

export async function mergeProducts(payload: MergeProductsPayload): Promise<ProductRoutingDetail> {
  return apiClient<ProductRoutingDetail>("/api/v1/admin/products/merge", {
    method: "POST",
    body: payload,
  });
}

export async function getProductRouting(productId: number): Promise<ProductRoutingDetail> {
  return apiClient<ProductRoutingDetail>(`/api/v1/admin/products/${productId}/routing`, {
    method: "GET",
  });
}

export async function updateProductRouting(
  productId: number,
  payload: UpdateProductRoutingPayload
): Promise<ProductRoutingDetail> {
  return apiClient<ProductRoutingDetail>(`/api/v1/admin/products/${productId}/routing`, {
    method: "PUT",
    body: payload,
  });
}

export async function unmergeProduct(productId: number): Promise<UnmergeProductResponse> {
  return apiClient<UnmergeProductResponse>(`/api/v1/admin/products/${productId}/unmerge`, {
    method: "POST",
  });
}

export async function getGroupingDiagnostics(): Promise<any> {
  return apiClient<any>(`/api/v1/admin/products/grouping/diagnostics`, {
    method: "GET",
  });
}
