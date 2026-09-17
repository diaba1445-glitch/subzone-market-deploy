import { test, expect } from '@playwright/test';

const BACKEND_TEST_URL = 'http://127.0.0.1:8009';

async function resetBackendState(): Promise<{ customer_token: string; telegram_user_id: number }> {
  const res = await fetch(`${BACKEND_TEST_URL}/api/v1/test/reset`, { method: 'POST' });
  if (!res.ok) throw new Error(`Backend reset failed: ${res.statusText}`);
  return res.json();
}

async function getBackendState(): Promise<any> {
  const res = await fetch(`${BACKEND_TEST_URL}/api/v1/test/state`);
  if (!res.ok) throw new Error(`Backend state query failed: ${res.statusText}`);
  return res.json();
}

let activeCustomerToken = '';

test.describe('Phase 8 Customer Economy E2E — Wallet & Withdrawals', () => {
  test.beforeEach(async ({ page }) => {
    const { customer_token } = await resetBackendState();
    activeCustomerToken = customer_token;
    await page.addInitScript(({ token }) => {
      localStorage.setItem('subzone_customer_token', token);
      localStorage.setItem('subzone_lang', 'ar');
    }, { token: customer_token });
  });

  test('Required Test 1 — Wallet: Loads authoritative balance on mobile viewport', async ({ page }) => {
    await page.goto('/market/wallet');

    // Verify title and currency badge
    await expect(page.locator('text=محفظة سب زون الرقمية')).toBeVisible();
    await expect(page.locator('text=EGP').first()).toBeVisible();

    // Verify authoritative 750.00 balance from test database
    await expect(page.locator('text=750.00')).toBeVisible();

    // Verify withdraw button is present and usable
    const withdrawBtn = page.getByRole('button', { name: /طلب سحب الأرباح/ });
    await expect(withdrawBtn).toBeVisible();
    await expect(withdrawBtn).toBeEnabled();

    // Confirm no horizontal overflow
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    const clientWidth = await page.evaluate(() => document.documentElement.clientWidth);
    expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 1);
  });

  test('Required Test 2 — Withdrawal Creation: Submits Vodafone Cash and shows active card', async ({ page }) => {
    await page.goto('/market/wallet');

    // 1. Open Withdrawal Modal
    await page.getByRole('button', { name: /طلب سحب الأرباح/ }).click();

    // 2. Fill Vodafone Cash details (100.00 EGP to 01012345678)
    const amountInput = page.locator('input[type="number"]');
    await amountInput.fill('100');

    const phoneInput = page.locator('input[placeholder*="010"]');
    await phoneInput.fill('01012345678');

    // 3. Confirm Withdrawal
    const submitBtn = page.getByRole('button', { name: /تأكيد طلب السحب/ });
    await expect(submitBtn).toBeEnabled();
    await submitBtn.click();

    // 4. Success dialog appears
    await expect(page.locator('text=تم إرسال طلب السحب بنجاح')).toBeVisible();
    await expect(page.locator('text=100.00 EGP').first()).toBeVisible();

    // Close success dialog
    await page.getByRole('button', { name: /حسناً، تم/ }).click();

    // 5. Active withdrawal card appears on wallet page
    const activeCard = page.locator('text=طلب سحب نشط');
    await expect(activeCard).toBeVisible();
    await expect(page.locator('text=100.00 EGP').first()).toBeVisible();
    await expect(page.locator('text=قيد المراجعة').first()).toBeVisible();

    // 6. Verify backend database state
    const dbState = await getBackendState();
    expect(dbState.wallet_balance).toBe('650.00'); // 750 - 100
    expect(dbState.wallet_locked).toBe('100.00');
    expect(dbState.withdrawals_count).toBe(1);
    expect(dbState.withdrawals[0].amount).toBe('100.00');
    expect(dbState.withdrawals[0].status).toBe('REQUESTED');
    expect(dbState.withdrawals[0].destination_type).toBe('vodafone_cash');
  });

  test('Required Test 3 — Withdrawal Idempotency: Retries with same key across network drop', async ({ page }) => {
    await page.goto('/market/wallet');

    // 1. Open Withdrawal Modal
    await page.getByRole('button', { name: /طلب سحب الأرباح/ }).click();

    await page.locator('input[type="number"]').fill('150');
    await page.locator('input[placeholder*="010"]').fill('01099887766');

    // 2. Intercept and abort the FIRST submission to simulate network drop
    let attemptCount = 0;
    const capturedKeys: string[] = [];

    await page.route('**/api/v1/market/me/withdrawals', async (route) => {
      if (route.request().method() === 'POST') {
        attemptCount++;
        const postData = route.request().postDataJSON();
        if (postData?.idempotency_key) {
          capturedKeys.push(postData.idempotency_key);
        }

        if (attemptCount === 1) {
          // Abort first attempt (simulating timeout / connection drop)
          await route.abort('failed');
          return;
        }
      }
      await route.continue();
    });

    // 3. First Click (will fail due to network abort)
    await page.getByRole('button', { name: /تأكيد طلب السحب/ }).click();

    // UI displays error message
    await expect(
      page.locator('text=Failed to fetch')
        .or(page.locator('text=فشل إرسال طلب السحب'))
        .or(page.locator('text=API request failed'))
    ).toBeVisible();

    // 4. Retry Click (without changing modal state or closing)
    const retryBtn = page.getByRole('button', { name: /تأكيد طلب السحب/ });
    await expect(retryBtn).toBeEnabled();
    await retryBtn.click();

    // 5. Retry succeeds
    await expect(page.locator('text=تم إرسال طلب السحب بنجاح')).toBeVisible();

    // 6. CRITICAL IDEMPOTENCY ASSERTION:
    // Both attempts must have sent the exact same idempotency key
    expect(attemptCount).toBe(2);
    expect(capturedKeys.length).toBe(2);
    expect(capturedKeys[0]).toBe(capturedKeys[1]);

    // 7. Verify DB has EXACTLY ONE withdrawal record (not two)
    const dbState = await getBackendState();
    expect(dbState.withdrawals_count).toBe(1);
    expect(dbState.withdrawals[0].amount).toBe('150.00');
    expect(dbState.withdrawals[0].idempotency_key).toBe(capturedKeys[0]);
  });

  test('Required Test 4 — Withdrawal Cancellation: Releases locked balance and removes active card', async ({ page }) => {
    // 1. Create initial withdrawal of 200 EGP directly on backend using active session
    const createRes = await fetch(`${BACKEND_TEST_URL}/api/v1/market/me/withdrawals`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${activeCustomerToken}`,
      },
      body: JSON.stringify({
        amount: 200,
        destination_type: 'vodafone_cash',
        destination_account: '01011223344',
        idempotency_key: 'test_cancel_flow_key_1',
      }),
    });
    expect(createRes.ok).toBe(true);

    // 2. Open wallet page: active withdrawal is shown
    await page.goto('/market/wallet');
    await expect(page.locator('text=طلب سحب نشط')).toBeVisible();
    await expect(page.locator('text=200.00 EGP').first()).toBeVisible();
    await expect(page.locator('text=محجوز لطلبات السحب: 200.00 ج.م')).toBeVisible();

    // 3. Click cancel button on active card
    const cancelBtn = page.getByRole('button', { name: /إلغاء طلب السحب واستعادة الرصيد/ });
    await expect(cancelBtn).toBeVisible();
    await cancelBtn.click();

    // 4. Confirmation dialog appears
    await expect(page.locator('text=تأكيد إلغاء السحب')).toBeVisible();
    const confirmCancelBtn = page.getByRole('button', { name: /نعم، إلغاء/ });
    await confirmCancelBtn.click();

    // 5. Active card disappears and wallet balance restores
    await expect(page.locator('text=طلب سحب نشط')).not.toBeVisible();
    await expect(page.locator('text=750.00')).toBeVisible();

    // 6. Verify backend state: status is CANCELLED, locked is 0.00, balance restored to 750.00
    const dbState = await getBackendState();
    expect(dbState.wallet_balance).toBe('750.00');
    expect(dbState.wallet_locked).toBe('0.00');
    expect(dbState.withdrawals[0].status).toBe('CANCELLED');
  });

  test('Required Test 5 — Withdrawal History: Masks destination and omits sensitive admin fields', async ({ page }) => {
    // 1. Create withdrawal via API using active session
    const createRes = await fetch(`${BACKEND_TEST_URL}/api/v1/market/me/withdrawals`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${activeCustomerToken}`,
      },
      body: JSON.stringify({
        amount: 300,
        destination_type: 'vodafone_cash',
        destination_account: '01012345678',
        idempotency_key: 'test_history_mask_key_1',
      }),
    });
    expect(createRes.ok).toBe(true);

    await page.goto('/market/wallet');

    // 2. Navigate to withdrawal history section on wallet page
    await expect(page.locator('text=سجل السحوبات')).toBeVisible();

    // 3. Verify destination account is properly masked (010****5678)
    await expect(page.locator('text=010****5678').first()).toBeVisible();

    // 4. Plaintext full destination number should NOT appear in customer page HTML
    const pageContent = await page.content();
    expect(pageContent).not.toContain('01012345678');

    // 5. Verify sensitive internal fields are absent from customer HTML
    expect(pageContent).not.toContain('admin_notes');
    expect(pageContent).not.toContain('failure_reason');
    expect(pageContent).not.toContain('external_payout_reference');
  });
});
