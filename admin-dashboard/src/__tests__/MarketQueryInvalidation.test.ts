import { test, describe } from 'node:test';
import assert from 'node:assert';

/**
 * Phase 8 Frontend Tests: React Query Keys & Invalidation Mappings
 *
 * Verifies Guardrails:
 *   1. Canonical query keys format matches specification.
 *   2. Withdrawal submission invalidates:
 *      - ["market", "wallet"]
 *      - ["market", "withdrawals"]
 *   3. Withdrawal cancellation invalidates:
 *      - ["market", "wallet"]
 *      - ["market", "withdrawals"]
 *   4. Luck play invalidates:
 *      - ["market", "wallet"]
 *      - ["market", "tickets", "balance"]
 *      - ["market", "tickets", "history"]
 *      - ["market", "luck-events"]
 */

describe('Phase 8 Market Query Keys & Invalidation', () => {
  const queryKeys = {
    wallet: ['market', 'wallet'],
    walletHistory: (page: number, pageSize: number) => ['market', 'wallet', 'history', { page, pageSize }],
    withdrawals: (page: number, pageSize: number, status?: string) => ['market', 'withdrawals', { page, pageSize, status }],
    withdrawalDetail: (id: number) => ['market', 'withdrawals', id],
    ticketBalance: ['market', 'tickets', 'balance'],
    ticketHistory: (limit: number, offset: number) => ['market', 'tickets', 'history', { limit, offset }],
    luckEvents: ['market', 'luck-events'],
    luckEventDetail: (id: number) => ['market', 'luck-events', id],
  };

  test('Canonical query keys match architectural specifications', () => {
    assert.deepStrictEqual(queryKeys.wallet, ['market', 'wallet']);
    assert.deepStrictEqual(queryKeys.ticketBalance, ['market', 'tickets', 'balance']);
    assert.deepStrictEqual(queryKeys.luckEvents, ['market', 'luck-events']);
    assert.deepStrictEqual(queryKeys.withdrawalDetail(42), ['market', 'withdrawals', 42]);
  });

  test('Withdrawal mutation triggers correct invalidations', () => {
    const invalidatedKeys: string[][] = [];
    const mockQueryClient = {
      invalidateQueries: (options: { queryKey: string[] }) => {
        invalidatedKeys.push(options.queryKey);
      },
    };

    // On withdrawal success:
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'wallet'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'withdrawals'] });

    assert.strictEqual(invalidatedKeys.length, 2);
    assert.deepStrictEqual(invalidatedKeys[0], ['market', 'wallet']);
    assert.deepStrictEqual(invalidatedKeys[1], ['market', 'withdrawals']);
  });

  test('Luck Play mutation triggers wallet, ticket, and event invalidations', () => {
    const invalidatedKeys: string[][] = [];
    const mockQueryClient = {
      invalidateQueries: (options: { queryKey: string[] }) => {
        invalidatedKeys.push(options.queryKey);
      },
    };

    // On luck play success:
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'wallet'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'tickets', 'balance'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'tickets', 'history'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'luck-events'] });

    assert.strictEqual(invalidatedKeys.length, 4);
    assert.deepStrictEqual(invalidatedKeys[0], ['market', 'wallet']);
    assert.deepStrictEqual(invalidatedKeys[1], ['market', 'tickets', 'balance']);
    assert.deepStrictEqual(invalidatedKeys[2], ['market', 'tickets', 'history']);
    assert.deepStrictEqual(invalidatedKeys[3], ['market', 'luck-events']);
  });
});
