import { apiClient } from "./client";

export type SupportPurchaseStatus = "NEW" | "IN_PROGRESS" | "COMPLETED" | "CANCELLED";

export interface SupportPurchaseInquiry {
  id: number;
  reference: string;
  product_id: number | null;
  product_name: string;
  quantity: number;
  status: SupportPurchaseStatus;
  admin_note: string | null;
  customer_telegram_id: number;
  customer_username: string | null;
  customer_first_name: string | null;
  customer_last_name: string | null;
  support_conversation_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface SupportPurchaseInquiryList {
  items: SupportPurchaseInquiry[];
  total: number;
}

export async function getSupportPurchaseInquiries(
  status?: SupportPurchaseStatus | "",
  offset = 0,
  limit = 20,
): Promise<SupportPurchaseInquiryList> {
  return apiClient<SupportPurchaseInquiryList>("/api/v1/admin/purchase-inquiries", {
    method: "GET",
    params: { status: status || undefined, limit, offset },
  });
}

export async function updateSupportPurchaseInquiry(
  inquiryId: number,
  payload: { status: SupportPurchaseStatus; admin_note: string | null }
): Promise<SupportPurchaseInquiry> {
  return apiClient<SupportPurchaseInquiry>(`/api/v1/admin/purchase-inquiries/${inquiryId}`, {
    method: "PATCH",
    body: payload,
  });
}
