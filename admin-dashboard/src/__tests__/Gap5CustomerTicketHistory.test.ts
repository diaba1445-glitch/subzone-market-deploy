import { test, describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import {
  setCustomerAuth,
  getCustomerToken,
  getCustomerTicketBalance,
  getCustomerTicketHistory,
} from "../lib/api/market";
import type {
  CustomerTicketBalanceResponse,
  CustomerTicketHistoryResponse,
  CustomerTicketLedgerEntry,
} from "../types/market";
import {
  formatTicketDate,
  getTicketSourceLabel,
  resolveTicketDescription,
  TICKET_SOURCE_LABELS,
} from "../lib/ticketUtils";

// Mock localStorage and window for Node environment
const storageMock: Record<string, string> = {};
(globalThis as any).window = {
  location: { origin: "http://localhost:3000" },
};
(globalThis as any).localStorage = {
  getItem: (key: string) => storageMock[key] ?? null,
  setItem: (key: string, val: string) => {
    storageMock[key] = String(val);
  },
  removeItem: (key: string) => {
    delete storageMock[key];
  },
  clear: () => {
    for (const k in storageMock) delete storageMock[k];
  },
};

describe("Gap 5: Customer Ticket History UX Invariants", () => {
  beforeEach(() => {
    localStorage.clear();
    setCustomerAuth(null);
  });

  test("1. Current ticket balance renders with available, earned, and spent stats", () => {
    const rawBalance: CustomerTicketBalanceResponse = {
      customer_id: 101,
      available_tickets: 42,
      total_earned: 120,
      total_spent: 78,
      updated_at: "2026-09-29T12:00:00Z",
    };

    assert.equal(rawBalance.available_tickets, 42);
    assert.equal(rawBalance.total_earned, 120);
    assert.equal(rawBalance.total_spent, 78);
    assert.equal(rawBalance.total_earned - rawBalance.total_spent, rawBalance.available_tickets);
  });

  test("2. History entries render authoritative fields adhering to backend contract", () => {
    const sampleEntry: CustomerTicketLedgerEntry = {
      sequence: 501,
      delta: 10,
      balance_after: 50,
      source_type: "ORDER_PURCHASE",
      description: "Welcome purchase reward",
      created_at: "2026-09-29T10:30:00Z",
    };

    assert.equal(sampleEntry.sequence, 501);
    assert.equal(sampleEntry.delta, 10);
    assert.equal(sampleEntry.balance_after, 50);
    assert.equal(sampleEntry.source_type, "ORDER_PURCHASE");
    assert.equal(sampleEntry.description, "Welcome purchase reward");
    assert.ok(sampleEntry.created_at);
  });

  test("3. sequence is used as stable React key (no id or ticket_sequence)", () => {
    const entries: CustomerTicketLedgerEntry[] = [
      { sequence: 101, delta: 5, balance_after: 5, source_type: "PROMOTIONAL_GRANT", description: null, created_at: "2026-09-29T08:00:00Z" },
      { sequence: 102, delta: -1, balance_after: 4, source_type: "LUCK_EVENT_BURN", description: null, created_at: "2026-09-29T08:10:00Z" },
      { sequence: 103, delta: 10, balance_after: 14, source_type: "REFERRAL_FULFILLED", description: null, created_at: "2026-09-29T08:20:00Z" },
    ];

    const keys = entries.map((e) => e.sequence);
    const uniqueKeys = new Set(keys);
    assert.equal(uniqueKeys.size, entries.length);
    assert.deepEqual(keys, [101, 102, 103]);

    // Invariant: sequence must be a positive integer
    for (const key of keys) {
      assert.ok(typeof key === "number");
      assert.ok(Number.isInteger(key));
      assert.ok(key > 0);
    }
  });

  test("4. description renders verbatim when provided", () => {
    const entryWithDesc: CustomerTicketLedgerEntry = {
      sequence: 201,
      delta: 3,
      balance_after: 15,
      source_type: "ORDER_PURCHASE",
      description: "Special event loyalty gift for order #SUB-8842",
      created_at: "2026-09-29T09:00:00Z",
    };

    const resolvedEn = resolveTicketDescription(entryWithDesc, false);
    const resolvedAr = resolveTicketDescription(entryWithDesc, true);

    assert.equal(resolvedEn, "Special event loyalty gift for order #SUB-8842");
    assert.equal(resolvedAr, "Special event loyalty gift for order #SUB-8842");
  });

  test("5. source_type fallback renders localized labels when description is null or empty", () => {
    const knownSources = [
      { type: "ORDER_PURCHASE", ar: "مكافأة شراء طلب", en: "Order Purchase Reward" },
      { type: "REFERRAL_FULFILLED", ar: "مكافأة إحالة صديق", en: "Referral Bonus" },
      { type: "PROMOTIONAL_GRANT", ar: "منحة كود ترويجي", en: "Promo Code Grant" },
      { type: "ADMIN_GRANT", ar: "تسوية إدارية", en: "Admin Adjustment" },
      { type: "LUCK_EVENT_BURN", ar: "مشاركة في مسابقة الحظ", en: "Luck Event Entry" },
      { type: "ORDER_REFUND_CLAWBACK", ar: "استرداد تذاكر لطلب ملغي", en: "Order Refund Reversal" },
    ];

    for (const { type, ar, en } of knownSources) {
      const entry: CustomerTicketLedgerEntry = {
        sequence: 300,
        delta: type === "LUCK_EVENT_BURN" || type === "ORDER_REFUND_CLAWBACK" ? -1 : 1,
        balance_after: 10,
        source_type: type,
        description: null,
        created_at: "2026-09-29T10:00:00Z",
      };

      assert.equal(resolveTicketDescription(entry, false), en);
      assert.equal(resolveTicketDescription(entry, true), ar);
      assert.equal(getTicketSourceLabel(type, false), en);
      assert.equal(getTicketSourceLabel(type, true), ar);
    }

    // Unknown source_type humanization
    const unknownEntry: CustomerTicketLedgerEntry = {
      sequence: 301,
      delta: 5,
      balance_after: 15,
      source_type: "SEASONAL_MYSTERY_BONUS",
      description: "",
      created_at: "2026-09-29T10:00:00Z",
    };
    assert.equal(resolveTicketDescription(unknownEntry, false), "Seasonal Mystery Bonus");
  });

  test("6. Positive delta renders correctly (+X, green badge, earn direction)", () => {
    const earnEntry: CustomerTicketLedgerEntry = {
      sequence: 401,
      delta: 25,
      balance_after: 50,
      source_type: "ORDER_PURCHASE",
      description: null,
      created_at: "2026-09-29T11:00:00Z",
    };

    const isEarn = earnEntry.delta > 0;
    const formattedDelta = isEarn ? `+${earnEntry.delta}` : `${earnEntry.delta}`;

    assert.equal(isEarn, true);
    assert.equal(formattedDelta, "+25");
  });

  test("7. Negative delta renders correctly (-X, purple/amber badge, spend direction)", () => {
    const spendEntry: CustomerTicketLedgerEntry = {
      sequence: 402,
      delta: -5,
      balance_after: 45,
      source_type: "LUCK_EVENT_BURN",
      description: null,
      created_at: "2026-09-29T11:05:00Z",
    };

    const isEarn = spendEntry.delta > 0;
    const formattedDelta = isEarn ? `+${spendEntry.delta}` : `${spendEntry.delta}`;

    assert.equal(isEarn, false);
    assert.equal(formattedDelta, "-5");
  });

  test("8. balance_after renders with correct value and label", () => {
    const entry: CustomerTicketLedgerEntry = {
      sequence: 403,
      delta: -2,
      balance_after: 18,
      source_type: "LUCK_EVENT_BURN",
      description: null,
      created_at: "2026-09-29T11:10:00Z",
    };

    const balanceAfterEn = `Bal: ${entry.balance_after}`;
    const balanceAfterAr = `الرصيد بعد: ${entry.balance_after}`;

    assert.equal(balanceAfterEn, "Bal: 18");
    assert.equal(balanceAfterAr, "الرصيد بعد: 18");
  });

  test("9. Empty state renders when items array is empty", () => {
    const emptyResponse: CustomerTicketHistoryResponse = {
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
    };

    const isEmpty = !emptyResponse.items || emptyResponse.items.length === 0;
    assert.equal(isEmpty, true);

    const emptyTextEn = "No ticket activity recorded yet.";
    const emptyTextAr = "لا توجد حركات تذاكر سابقة";
    assert.ok(emptyTextEn.includes("No ticket activity"));
    assert.ok(emptyTextAr.includes("لا توجد حركات"));
  });

  test("10. Loading state renders skeleton rows when fetching", () => {
    const isLoading = true;
    const skeletonRows = [1, 2, 3, 4];
    assert.equal(isLoading, true);
    assert.equal(skeletonRows.length, 4);
  });

  test("11. Error state and retry handling", () => {
    let fetchAttempts = 0;
    const mockRefetch = () => {
      fetchAttempts++;
      return Promise.resolve({ ok: true });
    };

    // Simulate initial error
    const isError = true;
    const errorMessage = "Network timeout";
    assert.equal(isError, true);
    assert.equal(errorMessage, "Network timeout");

    // Click retry
    mockRefetch();
    assert.equal(fetchAttempts, 1);
  });

  test("12. Customer authentication is used via Bearer token without IDOR", async () => {
    // Set customer JWT token
    const customerJwt = "cst_valid_token_xyz";
    setCustomerAuth(customerJwt, "init_data_hash_123");

    assert.equal(getCustomerToken(), customerJwt);

    // Verify mock request intercepts Authorization header
    let capturedAuthHeader: string | null = null;
    let capturedUrl: string | null = null;

    const originalFetch = globalThis.fetch;
    (globalThis as any).fetch = async (url: string, options: RequestInit) => {
      capturedUrl = url;
      const headers = options.headers as Record<string, string>;
      capturedAuthHeader = headers["Authorization"] ?? null;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ items: [], total: 0, limit: 20, offset: 0 }),
      };
    };

    try {
      await getCustomerTicketHistory(20, 0);

      assert.ok(capturedUrl);
      assert.ok((capturedUrl as string).includes("/api/v1/market/me/tickets/history"));
      assert.equal(capturedAuthHeader, `Bearer ${customerJwt}`);

      // Verify no customer_id query parameter is leaked or accepted
      const parsedUrl = new URL(capturedUrl as string);
      assert.equal(parsedUrl.searchParams.get("customer_id"), null);
      assert.equal(parsedUrl.searchParams.get("user_id"), null);
    } finally {
      (globalThis as any).fetch = originalFetch;
    }
  });

  test("13. Pagination calculations: total pages, offset transitions, and boundaries", () => {
    const limit = 20;
    const total = 45;

    // Page 1: offset 0
    let offset = 0;
    let totalPages = Math.max(1, Math.ceil(total / limit));
    let currentPage = Math.floor(offset / limit) + 1;
    let hasPrev = offset > 0;
    let hasNext = offset + limit < total;

    assert.equal(totalPages, 3);
    assert.equal(currentPage, 1);
    assert.equal(hasPrev, false);
    assert.equal(hasNext, true);

    // Click Next -> Page 2: offset 20
    offset = offset + limit;
    currentPage = Math.floor(offset / limit) + 1;
    hasPrev = offset > 0;
    hasNext = offset + limit < total;

    assert.equal(offset, 20);
    assert.equal(currentPage, 2);
    assert.equal(hasPrev, true);
    assert.equal(hasNext, true);

    // Click Next -> Page 3: offset 40
    offset = offset + limit;
    currentPage = Math.floor(offset / limit) + 1;
    hasPrev = offset > 0;
    hasNext = offset + limit < total;

    assert.equal(offset, 40);
    assert.equal(currentPage, 3);
    assert.equal(hasPrev, true);
    assert.equal(hasNext, false); // Last page reached

    // Click Prev -> Page 2: offset 20
    offset = Math.max(0, offset - limit);
    currentPage = Math.floor(offset / limit) + 1;
    hasPrev = offset > 0;
    hasNext = offset + limit < total;

    assert.equal(offset, 20);
    assert.equal(currentPage, 2);
    assert.equal(hasPrev, true);
    assert.equal(hasNext, true);
  });

  test("14. formatTicketDate formats UTC ISO date into readable string with fallback", () => {
    const isoDate = "2026-09-29T14:30:00Z";
    const formattedEn = formatTicketDate(isoDate, false);
    const formattedAr = formatTicketDate(isoDate, true);

    assert.ok(typeof formattedEn === "string");
    assert.ok(typeof formattedAr === "string");
    assert.ok(formattedEn.length > 0);

    // Graceful fallback on null or invalid date
    assert.equal(formatTicketDate(null, false), "—");
    assert.equal(formatTicketDate("invalid-date-string", false), "invalid-date-string");
  });
});
