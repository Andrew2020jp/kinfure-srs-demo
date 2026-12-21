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

// Use only the visible review queue, never the scheduler's internal state.
async function checkReviewAt(page, time, expectedDue) {
  await page.clock.setFixedTime(new Date(time + '+09:00'));
  await page.reload();
  const review = page.locator('[data-k="review"]');
  await expect(review).toBeVisible();
  const due = await review.isEnabled();
  console.log(`${time} JST | ${items[0].w} | ${due ? 'due' : 'not due'}`);
  expect(due, time).toBe(expectedDue);
  await expect(review.locator('.cnt')).toHaveText(expectedDue ? '1語' : '0語');
  if (expectedDue) {
    await review.click();
    await expect(page.locator('.opt')).toHaveCount(0);
    await page.locator('#btnReveal').click();
    await expect(page.locator('.ansline .w')).toHaveText(items[0].w);
  }
}

// Both learners start with the same correct answer. Only their recall grade differs.
for (const scenario of [
  { name: 'remembered', grade: 'わかった', due: '2026-09-13' },
  { name: 'forgotten', grade: 'わからない', due: '2026-09-08' },
]) {
  test(`midnight review schedule: ${scenario.name}`, async ({ page }, testInfo) => {
    await page.locator('#opts').getByText(items[0].w, { exact: true }).click();
    await expect(page.locator('#exp .hint')).toContainText('次回 2026-09-07');

    await checkReviewAt(page, '2026-09-06T23:59:59', false);
    await checkReviewAt(page, '2026-09-07T00:00:00', true);
    await page.locator('#grade').getByText(scenario.grade, { exact: true }).click();

    const hint = page.locator('#exp .hint');
    await expect(hint).toContainText('次回 ' + scenario.due);
    console.log(`${scenario.name} | ${await hint.innerText()}`);
    await testInfo.attach('Review feedback', {
      body: await page.locator('.card').screenshot(),
      contentType: 'image/png',
    });

    await checkReviewAt(page, '2026-09-07T23:59:59', false);
    await checkReviewAt(page, '2026-09-08T00:00:00', scenario.name === 'forgotten');
    if (scenario.name === 'remembered') {
      await checkReviewAt(page, '2026-09-12T23:59:59', false);
      await checkReviewAt(page, '2026-09-13T00:00:00', true);
    }
  });
}
