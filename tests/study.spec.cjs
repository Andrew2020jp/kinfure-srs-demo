const { test, expect } = require('@playwright/test');
const { items, quota } = require('../sample/sample_deck.json');

test.beforeEach(async ({ page }) => {
  // Keep daily scheduling stable even if a run crosses midnight.
  await page.clock.setFixedTime(new Date('2026-09-06T12:00:00+09:00'));
  await page.route('https://fonts.googleapis.com/**', route => route.abort());
  await page.goto('/');
  await page.locator('[data-k="daily"]').click();
});

test('complete the daily deck, see the score and retain progress after reload', async ({ page }) => {
  const deck = items.slice(0, quota);
  expect(deck.length).toBeGreaterThan(0);
  for (const item of deck) {
    await expect(page.locator('.opt')).toHaveCount(4);
    await page.locator('#opts').getByText(item.w, { exact: true }).click();
    await expect(page.locator('.verdict')).toHaveText('正解');
    await expect(page.locator('.fullph')).toHaveText(item.full);
    await page.locator('#next').click();
  }
  await expect(page.locator('.done h2')).toHaveText(`${deck.length} 問おわり`);
  await expect(page.locator('.score b')).toHaveText([String(deck.length), '0', String(deck.length)]);
  await page.reload();
  await expect(page.locator('#qN')).toHaveText(String(deck.length));
  await expect(page.locator('[data-k="daily"]')).toBeDisabled();
});

test('a wrong choice reveals the answer and stays on screen until Next', async ({ page }) => {
  const first = items[0];
  await page.locator('.opt').filter({ hasNotText: first.w }).first().click();
  await expect(page.locator('.verdict')).toHaveText('誤答');
  await expect(page.locator('.opt.reveal .t')).toHaveText(first.w);
  await expect(page.locator('.opt:disabled')).toHaveCount(4);
  await expect(page.locator('.fullph')).toHaveText(first.full);
  await page.locator('#next').click();
  await expect(page.locator('.verdict')).toHaveCount(0);
  await expect(page.locator('.no b')).toHaveText(String(items[1].n).padStart(3, '0'));
});
