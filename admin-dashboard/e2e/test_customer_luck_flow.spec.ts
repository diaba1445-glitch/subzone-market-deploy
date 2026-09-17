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

test.describe('Phase 8 Customer Economy E2E — Luck Arena & Wheel', () => {
  test.beforeEach(async ({ page }) => {
    const { customer_token } = await resetBackendState();
    activeCustomerToken = customer_token;
    await page.addInitScript(({ token }) => {
      localStorage.setItem('subzone_customer_token', token);
      localStorage.setItem('subzone_lang', 'ar');
    }, { token: customer_token });
  });

  test('Required Test 6 — Luck Arena: Plays event, renders authoritative server win, updates tickets & wallet', async ({ page }) => {
    // 1. Open Luck Arena
    await page.goto('/market/luck');

    // 2. Assert Luck Arena header & ticket balance (10 tickets)
    await expect(page.locator('text=ساحة سحوبات الحظ')).toBeVisible();
    await expect(page.locator('text=10').first()).toBeVisible();

    // 3. Assert Active Luck Event is rendered
    await expect(page.locator('text=سحب عجلة الحظ اليومي')).toBeVisible();
    await expect(page.locator('text=2').first()).toBeVisible();

    // 4. Open Play Modal
    const playBtn = page.getByRole('button', { name: /العب الآن/ });
    await expect(playBtn).toBeVisible();
    await playBtn.click();

    // 5. Modal appears with cost and action
    await expect(page.locator('text=تكلفة المحاولة: 2 تذكرة')).toBeVisible();
    const spinBtn = page.getByRole('button', { name: /ابدأ السحب الآن/ });
    await expect(spinBtn).toBeVisible();
    await spinBtn.click();

    // 6. Authoritative result appears (100% win configured on test event)
    await expect(page.locator('text=تهانينا! فوز محقق!')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=+50.00 EGP')).toBeVisible();

    // 7. Close result modal
    await page.getByRole('button', { name: /حسناً، متابعة/ }).click();

    // 8. Assert ticket balance updated on UI (10 - 2 = 8)
    await expect(page.locator('text=8').first()).toBeVisible();

    // 9. Navigate to wallet and verify balance is 800.00 (750 + 50)
    await page.goto('/market/wallet');
    await expect(page.locator('text=800.00')).toBeVisible();

    // 10. Verify backend database state
    const dbState = await getBackendState();
    expect(dbState.tickets_available).toBe(8);
    expect(dbState.wallet_balance).toBe('800.00');
  });

  test('Required Test 7 — Luck Idempotency: Retries with same attempt_id across network drop', async ({ page }) => {
    await page.goto('/market/luck');

    // 1. Open Play Modal
    await page.getByRole('button', { name: /العب الآن/ }).click();
    await expect(page.locator('text=تكلفة المحاولة: 2 تذكرة')).toBeVisible();

    // 2. Intercept and abort the FIRST play request
    let attemptCount = 0;
    const capturedAttemptIds: string[] = [];

    await page.route('**/api/v1/market/luck-events/*/play', async (route) => {
      if (route.request().method() === 'POST') {
        attemptCount++;
        const postData = route.request().postDataJSON();
        if (postData?.attempt_id) {
          capturedAttemptIds.push(postData.attempt_id);
        }

        if (attemptCount === 1) {
          await route.abort('failed');
          return;
        }
      }
      await route.continue();
    });

    // 3. First Click (fails due to abort)
    await page.getByRole('button', { name: /ابدأ السحب الآن/ }).click();

    // Error message appears
    await expect(
      page.locator('text=فشلت المحاولة')
        .or(page.locator('text=Failed to fetch'))
        .or(page.locator('text=API request failed'))
    ).toBeVisible();

    // 4. Retry Click
    const retryBtn = page.getByRole('button', { name: /ابدأ السحب الآن/ });
    await expect(retryBtn).toBeEnabled();
    await retryBtn.click();

    // 5. Authoritative result appears on retry
    await expect(page.locator('text=تهانينا! فوز محقق!')).toBeVisible({ timeout: 10000 });

    // 6. CRITICAL IDEMPOTENCY ASSERTION:
    // Both attempts must have sent the exact same attempt_id
    expect(attemptCount).toBe(2);
    expect(capturedAttemptIds.length).toBe(2);
    expect(capturedAttemptIds[0]).toBe(capturedAttemptIds[1]);

    // 7. Verify exactly ONE deduction and ONE credit occurred on backend
    const dbState = await getBackendState();
    expect(dbState.tickets_available).toBe(8); // Deducted 2 once, NOT 4
    expect(dbState.wallet_balance).toBe('800.00'); // Credited 50 once, NOT 100
  });

  test('Required Test 8 — Reduced Motion: Bypasses animation when prefers-reduced-motion is active', async ({ browser }) => {
    // 1. Create a fresh page context with reduced-motion explicitly enabled
    const context = await browser.newContext({
      reducedMotion: 'reduce',
      viewport: { width: 390, height: 844 },
    });
    const page = await context.newPage();

    await page.addInitScript(({ token }) => {
      localStorage.setItem('subzone_customer_token', token);
      localStorage.setItem('subzone_lang', 'ar');
    }, { token: activeCustomerToken });

    await page.goto('/market/luck');
    await page.getByRole('button', { name: /العب الآن/ }).click();

    // 2. Click play and measure time to reveal authoritative result
    const startTime = Date.now();
    await page.getByRole('button', { name: /ابدأ السحب الآن/ }).click();

    // With reduced motion, the 1.5s spinning delay is bypassed
    await expect(page.locator('text=تهانينا! فوز محقق!')).toBeVisible({ timeout: 5000 });
    const elapsed = Date.now() - startTime;

    // Normal users have a 1500ms setTimeout; reduced motion should finish well under 1400ms
    expect(elapsed).toBeLessThan(1400);

    await context.close();
  });
});
