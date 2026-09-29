import { test, describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { setCustomerAuth, getCustomerToken } from "../lib/api/market";
import type { CustomerTicketLedgerEntry } from "../types/market";

// Mock localStorage for node environment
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

describe("Phase A: Customer Auth & Ticket Ledger Contract (AUD-HIGH-01 & AUD-HIGH-02)", () => {
  beforeEach(() => {
    localStorage.clear();
    setCustomerAuth(null);
  });

  test("AUD-HIGH-01: setCustomerAuth stores and removes token from localStorage", () => {
    // 1. Initially null
    assert.equal(getCustomerToken(), null);
    assert.equal(localStorage.getItem("subzone_customer_token"), null);

    // 2. Set valid token
    setCustomerAuth("test_jwt_token_123", "tg_init_data_foo");
    assert.equal(localStorage.getItem("subzone_customer_token"), "test_jwt_token_123");
    assert.equal(getCustomerToken(), "test_jwt_token_123");

    // 3. Clear auth with null
    setCustomerAuth(null);

    // 4. Verify localStorage item is explicitly removed (not retaining stale token)
    assert.equal(localStorage.getItem("subzone_customer_token"), null);
    assert.equal(getCustomerToken(), null);

    // 5. Set another token (account switch)
    setCustomerAuth("switched_account_token_456");
    assert.equal(localStorage.getItem("subzone_customer_token"), "switched_account_token_456");
    assert.equal(getCustomerToken(), "switched_account_token_456");

    // 6. Clear with empty string
    setCustomerAuth("");
    assert.equal(localStorage.getItem("subzone_customer_token"), null);
    assert.equal(getCustomerToken(), null);
  });

  test("AUD-HIGH-02: CustomerTicketLedgerEntry uses sequence, description, and source_type fallback", () => {
    const rawBackendItem: CustomerTicketItem = {
      sequence: 1042,
      delta: 5,
      balance_after: 25,
      source_type: "ORDER_PURCHASE",
      description: "Loyalty tickets for order #ORD-999",
      created_at: "2026-09-29T12:00:00Z",
    };

    // Verify TypeScript type conformity
    const entry: CustomerTicketLedgerEntry = rawBackendItem;
    assert.equal(entry.sequence, 1042);
    assert.equal(entry.delta, 5);
    assert.equal(entry.balance_after, 25);
    assert.equal(entry.source_type, "ORDER_PURCHASE");
    assert.equal(entry.description, "Loyalty tickets for order #ORD-999");

    // Display resolver test: when description is present
    const resolveDisplayReason = (item: CustomerTicketLedgerEntry, isEarn: boolean, isRTL: boolean) =>
      item.description || item.source_type || (isEarn ? (isRTL ? "اكتساب تذاكر" : "Earned Tickets") : (isRTL ? "استخدام تذاكر" : "Used Tickets"));

    assert.equal(resolveDisplayReason(entry, true, false), "Loyalty tickets for order #ORD-999");

    // Display resolver test: when description is null, falls back to source_type
    const entryNoDesc: CustomerTicketLedgerEntry = {
      sequence: 1043,
      delta: -1,
      balance_after: 24,
      source_type: "LUCK_EVENT_BURN",
      description: null,
      created_at: "2026-09-29T12:05:00Z",
    };
    assert.equal(resolveDisplayReason(entryNoDesc, false, false), "LUCK_EVENT_BURN");

    // Key stability: unique sequence is non-undefined
    assert.ok(typeof entry.sequence === "number");
    assert.ok(entry.sequence > 0);
  });
});

interface CustomerTicketItem {
  sequence: number;
  delta: number;
  balance_after: number;
  source_type: string;
  description: string | null;
  created_at: string;
}
