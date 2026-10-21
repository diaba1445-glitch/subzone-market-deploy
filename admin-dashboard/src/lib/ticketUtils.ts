/**
 * admin-dashboard/src/lib/ticketUtils.ts
 *
 * Shared utilities, source type mappings, and formatting helpers
 * for Customer Ticket Ledger and History in SubZone Telegram Mini App.
 */

export interface TicketLedgerEntryLike {
  sequence: number;
  delta: number;
  balance_after: number;
  source_type: string;
  description?: string | null;
  created_at: string;
}

/** Recognized accounting source types with localized descriptions */
export const TICKET_SOURCE_LABELS: Record<string, { ar: string; en: string }> = {
  ORDER_PURCHASE: { ar: "مكافأة شراء طلب", en: "Order Purchase Reward" },
  ORDER_REWARD: { ar: "مكافأة طلب", en: "Order Reward" },
  REWARD: { ar: "مكافأة", en: "Reward" },
  REFERRAL_FULFILLED: { ar: "مكافأة إحالة صديق", en: "Referral Bonus" },
  PROMOTIONAL_GRANT: { ar: "منحة كود ترويجي", en: "Promo Code Grant" },
  ADMIN_GRANT: { ar: "تسوية إدارية", en: "Admin Adjustment" },
  LUCK_EVENT_BURN: { ar: "مشاركة في مسابقة الحظ", en: "Luck Event Entry" },
  ORDER_REFUND_CLAWBACK: { ar: "استرداد تذاكر لطلب ملغي", en: "Order Refund Reversal" },
};

/** Return a localized label for a ticket source_type */
export function getTicketSourceLabel(sourceType: string | null | undefined, isRTL: boolean = false): string {
  if (!sourceType || !sourceType.trim()) {
    return isRTL ? "حركة تذاكر" : "Ticket Movement";
  }
  const clean = sourceType.trim().toUpperCase();
  const mapped = TICKET_SOURCE_LABELS[clean];
  if (mapped) {
    return isRTL ? mapped.ar : mapped.en;
  }
  // Format snake_case fallback nicely: "SOME_NEW_TYPE" -> "Some New Type"
  return clean
    .toLowerCase()
    .replace(/_/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

/**
 * Resolve display description with strict priority:
 * 1. entry.description if non-empty
 * 2. localized source_type label
 * 3. generic fallback based on delta direction
 */
export function resolveTicketDescription(
  entry: { description?: string | null; source_type: string; delta: number },
  isRTL: boolean = false
): string {
  if (entry.description && entry.description.trim()) {
    return entry.description.trim();
  }
  if (entry.source_type && entry.source_type.trim()) {
    return getTicketSourceLabel(entry.source_type, isRTL);
  }
  return entry.delta > 0
    ? (isRTL ? "اكتساب تذاكر" : "Earned Tickets")
    : (isRTL ? "استخدام تذاكر" : "Used Tickets");
}

/** Format ticket creation date according to locale and RTL preference */
export function formatTicketDate(dateStr: string | null | undefined, isRTL: boolean = false): string {
  if (!dateStr) return "—";
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString(isRTL ? "ar-EG-u-nu-latn" : "en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return dateStr;
  }
}
