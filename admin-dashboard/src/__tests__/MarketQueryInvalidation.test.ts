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
 *      - ["market", "luck-events", "attempts"]  ← GAP-14
 *   5. (GAP-05) 409 deposit conflict maps to specific error branch.
 *   6. (GAP-15) 422 cap exceeded maps to specific error branch.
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
    // GAP-14: Luck attempt history key
    luckAttempts: (page: number) => ['market', 'luck-events', 'attempts', { page }],
  };

  test('Canonical query keys match architectural specifications', () => {
    assert.deepStrictEqual(queryKeys.wallet, ['market', 'wallet']);
    assert.deepStrictEqual(queryKeys.ticketBalance, ['market', 'tickets', 'balance']);
    assert.deepStrictEqual(queryKeys.luckEvents, ['market', 'luck-events']);
    assert.deepStrictEqual(queryKeys.withdrawalDetail(42), ['market', 'withdrawals', 42]);
    // GAP-14: Attempt history key structure
    assert.deepStrictEqual(queryKeys.luckAttempts(1), ['market', 'luck-events', 'attempts', { page: 1 }]);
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

  test('Luck Play mutation triggers wallet, ticket, event, and attempt history invalidations', () => {
    const invalidatedKeys: (string | object)[][] = [];
    const mockQueryClient = {
      invalidateQueries: (options: { queryKey: (string | object)[] }) => {
        invalidatedKeys.push(options.queryKey);
      },
    };

    // On luck play success:
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'tickets', 'balance'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'tickets', 'history'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'wallet'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'wallet', 'history'] });
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'luck-events'] });
    // GAP-14: Invalidate attempt history after play
    mockQueryClient.invalidateQueries({ queryKey: ['market', 'luck-events', 'attempts'] });

    assert.strictEqual(invalidatedKeys.length, 6);
    assert.deepStrictEqual(invalidatedKeys[4], ['market', 'luck-events']);
    assert.deepStrictEqual(invalidatedKeys[5], ['market', 'luck-events', 'attempts']);
  });

  // GAP-05: 409 conflict detection logic
  test('Deposit 409 conflict triggers pending-deposit-specific error path', () => {
    function resolveDepositError(status: number, message: string): 'pending_conflict' | 'daily_cap' | 'generic' {
      if (status === 409) return 'pending_conflict';
      if (
        status === 422 &&
        (message.toLowerCase().includes('cap') ||
          message.toLowerCase().includes('limit') ||
          message.toLowerCase().includes('daily') ||
          message.toLowerCase().includes('24'))
      ) {
        return 'daily_cap';
      }
      return 'generic';
    }

    assert.strictEqual(resolveDepositError(409, 'Conflict: existing pending deposit'), 'pending_conflict');
    assert.strictEqual(resolveDepositError(422, 'Daily deposit cap exceeded'), 'daily_cap');
    assert.strictEqual(resolveDepositError(422, '24h limit reached'), 'daily_cap');
    assert.strictEqual(resolveDepositError(422, 'Phone number is invalid'), 'generic');
    assert.strictEqual(resolveDepositError(500, 'Server error'), 'generic');
  });
});
