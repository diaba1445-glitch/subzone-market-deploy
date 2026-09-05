import { apiClient } from "./client";
import { Category } from "@/types/models";

export async function getCategories(): Promise<Category[]> {
  return apiClient<Category[]>("/api/v1/admin/categories", {
    method: "GET",
  });
}

export async function getCategory(id: number): Promise<Category> {
  return apiClient<Category>(`/api/v1/admin/categories/${id}`, {
    method: "GET",
  });
}

export interface CreateCategoryPayload {
  name: string;
  slug?: string;
  is_active?: boolean;
}

export async function createCategory(payload: CreateCategoryPayload): Promise<Category> {
  return apiClient<Category>("/api/v1/admin/categories", {
    method: "POST",
    body: payload,
  });
}

export interface UpdateCategoryPayload {
  name?: string;
  slug?: string;
  is_active?: boolean;
}

export async function updateCategory(id: number, payload: UpdateCategoryPayload): Promise<Category> {
  return apiClient<Category>(`/api/v1/admin/categories/${id}`, {
    method: "PATCH",
    body: payload,
  });
}

export async function deleteCategory(id: number): Promise<void> {
  return apiClient<void>(`/api/v1/admin/categories/${id}`, {
    method: "DELETE",
  });
}
