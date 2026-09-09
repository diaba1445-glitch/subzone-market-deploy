import { apiClient } from "./client";
import {
  ReferralSettingsResponse,
  ReferralSettingsUpdateRequest,
  ReferralStatsResponse,
  ReferralListResponse,
} from "@/types/models";

export async function getReferralSettings(): Promise<ReferralSettingsResponse> {
  return apiClient<ReferralSettingsResponse>("/api/v1/admin/referrals/settings", {
    method: "GET",
  });
}

export async function updateReferralSettings(
  data: ReferralSettingsUpdateRequest
): Promise<ReferralSettingsResponse> {
  return apiClient<ReferralSettingsResponse>("/api/v1/admin/referrals/settings", {
    method: "PUT",
    body: data,
  });
}

export async function getReferralStats(): Promise<ReferralStatsResponse> {
  return apiClient<ReferralStatsResponse>("/api/v1/admin/referrals/stats", {
    method: "GET",
  });
}

export async function listReferrals(
  page: number = 1,
  pageSize: number = 20,
  status?: string
): Promise<ReferralListResponse> {
  return apiClient<ReferralListResponse>("/api/v1/admin/referrals/list", {
    method: "GET",
    params: {
      page,
      page_size: pageSize,
      status: status || undefined,
    },
  });
}
