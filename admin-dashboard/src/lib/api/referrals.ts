import { apiClient } from "./client";
import {
  ReferralSettingsResponse,
  ReferralSettingsUpdateRequest,
  ReferralStatsResponse,
  ReferralListResponse,
  ReferralCompetition,
  ReferralCompetitionLiveResponse,
  CreateReferralCompetitionRequest,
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

export async function listReferralCompetitions(): Promise<ReferralCompetition[]> {
  return apiClient<ReferralCompetition[]>("/api/v1/admin/referrals/competitions", {
    method: "GET",
  });
}

export async function getCurrentReferralCompetition(): Promise<ReferralCompetition | null> {
  return apiClient<ReferralCompetition | null>("/api/v1/admin/referrals/competitions/current", {
    method: "GET",
  });
}

export async function createReferralCompetition(
  data: CreateReferralCompetitionRequest
): Promise<ReferralCompetition> {
  return apiClient<ReferralCompetition>("/api/v1/admin/referrals/competitions", {
    method: "POST",
    body: data,
  });
}

export async function getReferralCompetitionLive(
  competitionId: number
): Promise<ReferralCompetitionLiveResponse> {
  return apiClient<ReferralCompetitionLiveResponse>(
    `/api/v1/admin/referrals/competitions/${competitionId}/live`,
    {
      method: "GET",
    }
  );
}

export async function cancelReferralCompetition(
  competitionId: number
): Promise<ReferralCompetition> {
  return apiClient<ReferralCompetition>(
    `/api/v1/admin/referrals/competitions/${competitionId}/cancel`,
    {
      method: "POST",
    }
  );
}

export async function retryReferralCompetitionReward(
  competitionId: number
): Promise<ReferralCompetition> {
  return apiClient<ReferralCompetition>(
    `/api/v1/admin/referrals/competitions/${competitionId}/retry-reward`,
    {
      method: "POST",
    }
  );
}
