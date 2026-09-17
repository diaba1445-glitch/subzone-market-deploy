export interface ApiErrorDetail {
  code?: string;
  message?: string;
  current_status?: string;
  requested_status?: string;
  requested_action?: string;
  [key: string]: unknown;
}

export class ApiError extends Error {
  status: number;
  data: unknown;
  detail?: unknown;
  code?: string;

  constructor(status: number, message: string, data?: unknown, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
    this.detail = data;
    this.code = code;
  }
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages?: number;
  pages?: number;
  available_count?: number;
  out_of_stock_count?: number;
  balance_purchasable_count?: number;
  featured_count?: number;
  pending_approvals_count?: number;
  provider_balances?: Record<string, string>;
}
