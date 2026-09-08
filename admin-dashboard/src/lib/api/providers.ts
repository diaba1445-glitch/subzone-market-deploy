import { apiClient } from "./client";
import { Provider } from "@/types/models";

export async function getProviders(): Promise<Provider[]> {
  return apiClient<Provider[]>("/api/v1/admin/providers", {
    method: "GET",
  });
}
