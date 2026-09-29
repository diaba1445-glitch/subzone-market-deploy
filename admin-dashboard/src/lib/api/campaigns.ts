import { apiClient } from "./client";

export interface CampaignRule {
  id?: number;
  rule_type: string;
  tickets_awarded: number;
  min_order_amount?: number | null;
  max_tickets_per_user?: number | null;
  is_active?: boolean;
}

export interface CampaignPrize {
  id?: number;
  rank: number;
  prize_type: "PRODUCT" | "CUSTOM";
  product_id?: number | null;
  prize_title: string;
  prize_description?: string | null;
  prize_image_url?: string | null;
  winner_count: number;
}

export interface CampaignDrawInfo {
  id: number;
  status: string;
  total_tickets: number;
  total_participants: number;
  commit_hash: string;
  revealed_secret?: string | null;
  algorithm_version: string;
  drawn_at: string;
  triggered_by?: string | null;
}

export interface CampaignStats {
  total_tickets: number;
  participants_count: number;
  winners_count: number;
  pending_claims_count: number;
  claimed_count: number;
}

export interface CampaignItem {
  id: number;
  title: string;
  description?: string | null;
  banner_image_url?: string | null;
  status: string;
  starts_at: string;
  ends_at: string;
  allow_multiple_wins_per_user: boolean;
  auto_draw_on_end: boolean;
  winner_broadcast_enabled?: boolean;
  created_at: string;
  updated_at: string;
  stats?: CampaignStats;
  prizes_count?: number;
  rules_count?: number;
  prizes?: CampaignPrize[];
  rules?: CampaignRule[];
  draw?: CampaignDrawInfo | null;
}

export interface CampaignWinnerItem {
  id: number;
  campaign_id: number;
  draw_id: number;
  user_id: number;
  username?: string | null;
  telegram_user_id?: number | null;
  first_name?: string | null;
  prize_id: number;
  prize_type: string;
  prize_title: string;
  prize_image_url?: string | null;
  winning_ticket_number: number;
  claim_reference: string;
  fulfillment_status: "PENDING_CLAIM" | "CONTACTED" | "CLAIMED" | "CANCELLED";
  admin_notes?: string | null;
  notified_at?: string | null;
  claimed_at?: string | null;
  created_at: string;
  notification_status: string;
}

export interface CampaignParticipantItem {
  participant_id: number;
  user_id: number;
  telegram_user_id: number;
  username?: string | null;
  first_name?: string | null;
  total_tickets: number;
  win_probability_percent: number;
  updated_at: string;
}

export interface CampaignEntryItem {
  id: number;
  rule_id?: number | null;
  tickets_count: number;
  source_type: string;
  source_id: string;
  reason?: string | null;
  status: string;
  created_at: string;
  voided_at?: string | null;
  void_reason?: string | null;
}

export interface CreateCampaignPayload {
  title: string;
  description?: string | null;
  banner_image_url?: string | null;
  starts_at: string;
  ends_at: string;
  allow_multiple_wins_per_user?: boolean;
  auto_draw_on_end?: boolean;
  winner_broadcast_enabled?: boolean;
  rules: {
    rule_type: string;
    tickets_awarded: number;
    min_order_amount?: number | null;
    max_tickets_per_user?: number | null;
  }[];
  prizes: {
    rank: number;
    prize_type: "PRODUCT" | "CUSTOM";
    product_id?: number | null;
    prize_title: string;
    prize_description?: string | null;
    prize_image_url?: string | null;
    winner_count: number;
  }[];
}

export async function getCampaigns(params: { status?: string; page?: number; page_size?: number } = {}): Promise<{
  items: CampaignItem[];
  total: number;
  page: number;
  page_size: number;
}> {
  return apiClient("/api/v1/admin/campaigns", {
    method: "GET",
    params: params as Record<string, string | number | boolean | null | undefined>,
  });
}

export async function getCampaign(id: number): Promise<CampaignItem> {
  return apiClient(`/api/v1/admin/campaigns/${id}`, {
    method: "GET",
  });
}

export async function createCampaign(payload: CreateCampaignPayload): Promise<{ ok: boolean; campaign_id: number; status: string }> {
  return apiClient("/api/v1/admin/campaigns", {
    method: "POST",
    body: payload,
  });
}

export async function updateCampaign(id: number, payload: Partial<CreateCampaignPayload>): Promise<{ ok: boolean; campaign_id: number; status: string }> {
  return apiClient(`/api/v1/admin/campaigns/${id}`, {
    method: "PUT",
    body: payload,
  });
}

export async function activateCampaign(id: number): Promise<{ ok: boolean; status: string }> {
  return apiClient(`/api/v1/admin/campaigns/${id}/activate`, {
    method: "POST",
  });
}

export async function cancelCampaign(id: number): Promise<{ ok: boolean; status: string }> {
  return apiClient(`/api/v1/admin/campaigns/${id}/cancel`, {
    method: "POST",
  });
}

export async function getCampaignStats(id: number): Promise<CampaignStats> {
  return apiClient(`/api/v1/admin/campaigns/${id}/stats`, {
    method: "GET",
  });
}

export async function getCampaignParticipants(id: number, page = 1, pageSize = 50): Promise<{
  items: CampaignParticipantItem[];
  total: number;
  total_campaign_tickets: number;
  page: number;
  page_size: number;
}> {
  return apiClient(`/api/v1/admin/campaigns/${id}/participants`, {
    method: "GET",
    params: { page, page_size: pageSize },
  });
}

export async function getParticipantEntries(campaignId: number, userId: number): Promise<CampaignEntryItem[]> {
  return apiClient(`/api/v1/admin/campaigns/${campaignId}/participants/${userId}/entries`, {
    method: "GET",
  });
}

export async function simulateCampaignDraw(id: number, iterations = 1000): Promise<any> {
  return apiClient(`/api/v1/admin/campaigns/${id}/simulate`, {
    method: "POST",
    body: { iterations },
  });
}

export async function executeCampaignDraw(id: number, drawSeed?: string): Promise<any> {
  return apiClient(`/api/v1/admin/campaigns/${id}/draw`, {
    method: "POST",
    body: { draw_seed: drawSeed || null },
  });
}

export async function getCampaignWinners(id: number): Promise<CampaignWinnerItem[]> {
  return apiClient(`/api/v1/admin/campaigns/${id}/winners`, {
    method: "GET",
  });
}

export async function updateWinnerClaimStatus(
  winnerId: number,
  status: "PENDING_CLAIM" | "CONTACTED" | "CLAIMED" | "CANCELLED",
  adminNotes?: string | null
): Promise<{ ok: boolean; winner_id: number; fulfillment_status: string; claimed_at?: string; admin_notes?: string }> {
  return apiClient(`/api/v1/admin/campaigns/winners/${winnerId}/claim-status`, {
    method: "PUT",
    body: { status, admin_notes: adminNotes || null },
  });
}

export async function getCustomerActiveCampaign(): Promise<{
  campaign: any;
  won_prizes: any[];
}> {
  return apiClient("/api/v1/market/campaigns/active", {
    method: "GET",
  });
}
