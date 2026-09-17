import { test, expect } from '@playwright/test';

const BACKEND_TEST_URL = 'http://127.0.0.1:8009';

async function resetBackendState(): Promise<{ customer_token: string; telegram_user_id: number }> {
  const res = await fetch(`${BACKEND_TEST_URL}/api/v1/test/reset`, { method: 'POST' });
  if (!res.ok) throw new Error(`Backend reset failed: ${res.statusText}`);
  return res.json();
}

let activeCustomerToken = '';

const VIEWPORTS = [
  { name: '320x667 (iPhone SE)', width: 320, height: 667 },
  { name: '360x800 (Android Common)', width: 360, height: 800 },
  { name: '390x844 (iPhone 12/13/14)', width: 390, height: 844 },
  { name: '414x896 (iPhone XR/11)', width: 414, height: 896 },
];

test.describe('Phase 8 Customer Economy E2E — Mobile Viewports & Navigation', () => {
  test.beforeEach(async ({ page }) => {
    const { customer_token } = await resetBackendState();
    activeCustomerToken = customer_token;
    await page.addInitScript(({ token }) => {
      localStorage.setItem('subzone_customer_token', token);
      localStorage.setItem('subzone_lang', 'ar');
    }, { token: customer_token });
  });

  for (const vp of VIEWPORTS) {
    test(`Required Test 9 — Viewport ${vp.name}: No overflow, accessible navigation, touch targets`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });

      // 1. Check Wallet Page
      await page.goto('/market/wallet');

      // Wait for authoritative wallet balance to load from backend
      await expect(page.locator('text=750.00')).toBeVisible({ timeout: 10000 });

      // Verify no horizontal overflow
      let scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      let clientWidth = await page.evaluate(() => document.documentElement.clientWidth);
      expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 1);

      // Verify bottom navigation bar is visible and accessible
      const nav = page.locator('nav');
      await expect(nav).toBeVisible();

      // Verify key navigation items are visible
      await expect(page.locator('a[href="/market"]')).toBeVisible();
      await expect(page.locator('a[href="/market/wallet"]')).toBeVisible();
      await expect(page.locator('a[href="/market/luck"]')).toBeVisible();

      // Verify touch target for withdrawal button is usable and enabled
      const withdrawBtn = page.getByRole('button', { name: /طلب سحب الأرباح/ });
      await expect(withdrawBtn).toBeVisible();
      await expect(withdrawBtn).toBeEnabled();
      const btnBox = await withdrawBtn.boundingBox();
      expect(btnBox).not.toBeNull();
      if (btnBox) {
        expect(btnBox.height).toBeGreaterThanOrEqual(40); // 44px recommended min
      }

      // 2. Open Withdrawal Modal on this viewport
      await withdrawBtn.click();
      const modalHeader = page.locator('text=سحب رصيد المحفظة');
      await expect(modalHeader).toBeVisible();

      // Verify modal fits within the viewport height
      const modalBox = await page.locator('.max-h-\\[90vh\\]').first().boundingBox();
      expect(modalBox).not.toBeNull();
      if (modalBox) {
        expect(modalBox.height).toBeLessThanOrEqual(vp.height);
        expect(modalBox.width).toBeLessThanOrEqual(vp.width);
      }

      // Close modal
      await page.getByLabel('Close').click();

      // 3. Check Luck Arena Page on this viewport
      await page.goto('/market/luck');

      // Wait for ticket balance to load from backend
      await expect(page.locator('text=10').first()).toBeVisible({ timeout: 10000 });

      // Verify no horizontal overflow on luck page
      scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      clientWidth = await page.evaluate(() => document.documentElement.clientWidth);
      expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 1);

      // Verify event card play button is visible
      const playBtn = page.getByRole('button', { name: /العب الآن/ });
      await expect(playBtn).toBeVisible();
    });
  }
});
