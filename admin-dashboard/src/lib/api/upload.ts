import { apiClient } from "./client";

export interface UploadImageResult {
  url: string;
  full_url: string;
  filename: string;
  size: number;
}

export async function uploadImage(file: File): Promise<UploadImageResult> {
  const formData = new FormData();
  formData.append("file", file);

  return apiClient<UploadImageResult>("/api/v1/admin/upload/image", {
    method: "POST",
    body: formData,
  });
}
