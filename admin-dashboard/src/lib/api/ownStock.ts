import { apiClient } from "./client";

export interface OwnStockItemSummary {
  id: number;
  masked_value: string;
  delivery_message: string | null;
  status: "AVAILABLE" | "RESERVED" | "DELIVERED" | string;
  created_at: string;
}

export interface OwnStockInventory {
  available: number;
  reserved: number;
  delivered: number;
  total_items: number;
  items: OwnStockItemSummary[];
}

export interface OwnStockImportPreview {
  total_rows: number;
  valid_rows: number;
  error_count: number;
  errors: Array<{ row: number; error: string }>;
  can_import: boolean;
}

const ownStockPath = (productId: number) => `/api/v1/admin/products/${productId}/own-stock`;

export async function getOwnStockInventory(productId: number, page = 1): Promise<OwnStockInventory> {
  return apiClient<OwnStockInventory>(ownStockPath(productId), {
    params: { page, page_size: 50 },
  });
}

export async function addOwnStockItem(
  productId: number,
  payload: { delivery_value: string; delivery_message?: string | null },
): Promise<OwnStockItemSummary> {
  return apiClient<OwnStockItemSummary>(ownStockPath(productId), { method: "POST", body: payload });
}

export async function previewOwnStockImport(productId: number, file: File): Promise<OwnStockImportPreview> {
  const formData = new FormData();
  formData.append("file", file);
  return apiClient<OwnStockImportPreview>(`${ownStockPath(productId)}/import/preview`, {
    method: "POST",
    body: formData,
  });
}

export async function importOwnStockItems(productId: number, file: File): Promise<{ added: number }> {
  const formData = new FormData();
  formData.append("file", file);
  return apiClient<{ added: number }>(`${ownStockPath(productId)}/import`, {
    method: "POST",
    body: formData,
  });
}

export async function deleteOwnStockItem(productId: number, itemId: number): Promise<void> {
  return apiClient<void>(`${ownStockPath(productId)}/${itemId}`, { method: "DELETE" });
}

export function ownStockTemplateUrl(productId: number): string {
  return `${ownStockPath(productId)}/template`;
}
