import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { chromium } from 'playwright-core';

// Run against the built assets. No dev server, credentials or network access.
async function replayPage(t) {
  const browser = await chromium.launch({ channel: 'chrome' });
  t.after(() => browser.close());
  const page = await browser.newPage({ isMobile: true, viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(8000);
  await page.route('**/*', route => {
    const { origin, pathname } = new URL(route.request().url());
    if (origin !== 'https://replay.test' ||
        !(pathname === '/' || /^\/(assets|news)\/[\w.-]+\.(js|css|json)$/.test(pathname))) {
      return route.abort();
    }
    const path = pathname === '/' ? '/index.html' : pathname;
    return route.fulfill({ path: fileURLToPath(new URL('../dist' + path, import.meta.url)) });
  });
  await page.goto('https://replay.test/?view=replay');
  await page.locator('article').first().waitFor();
  return page;
}

test('replay controls have room for full dates, ticker and sentiment on phones', async t => {
  const page = await replayPage(t);
  await page.locator('[name=ticker]').selectOption('GOOGL');
  await page.locator('input[type=date]').fill('2026-05-11');
  await page.locator('[name=sentiment]').selectOption('Negative');
  await page.locator('article').first().waitFor();
  for (const width of [320, 360, 390, 430, 540, 700, 701]) {
    await page.setViewportSize({ width, height: 844 });
    const controls = await page.locator('.filters input, .filters select').evaluateAll(fields =>
      fields.map(field => {
        const { left, right, width } = field.getBoundingClientRect();
        return { value: field.value, left, right, width };
      }));
    assert.deepEqual(controls.map(c => c.value), ['GOOGL', '2026-05-11', 'Negative']);
    for (const field of controls) {
      assert.ok(field.left >= 0 && field.right <= width, field.value + ' leaves the viewport');
      assert.ok(field.width >= 160, field.value + ' too narrow at ' + width + 'px');
    }
  }
});

test('a historical citation survives a reload and focuses the right article', async t => {
  const page = await replayPage(t);
  const cutoff = page.locator('input[type=date]');
  await cutoff.fill('2026-05-12');
  await page.locator('article time[datetime^="2026-05-12"]').first().waitFor();
  const citation = page.locator('.brief .citation').first();
  const link = await citation.evaluate(a => a.href);
  const id = new URL(link).hash;
  await citation.click();
  await page.reload();
  await page.locator('article' + id + ':focus').waitFor();
  assert.equal(await cutoff.inputValue(), '2026-05-12');
  assert.equal(page.url(), link);
  await cutoff.fill('2026-05-11');
  await page.locator('article time[datetime^="2026-05-11"]').first().waitFor();
  assert.equal(await page.locator(id).count(), 0);
  assert.equal(new URL(page.url()).hash, '');
});

test('Back and Forward restore the filters on either side of a citation', async t => {
  const page = await replayPage(t);
  const cutoff = page.locator('input[type=date]');
  await cutoff.fill('2026-05-12');
  await page.locator('article time[datetime^="2026-05-12"]').first().waitFor();
  await page.locator('.brief .citation').first().click();
  await page.locator('article:focus').waitFor();
  await cutoff.fill('2026-05-11');
  await page.locator('article time[datetime^="2026-05-11"]').first().waitFor();
  await page.evaluate(() => history.back());
  await page.locator('article time[datetime^="2026-05-12"]').first().waitFor();
  assert.equal(await cutoff.inputValue(), '2026-05-12');
  await page.evaluate(() => history.forward());
  await page.locator('article time[datetime^="2026-05-11"]').first().waitFor();
  assert.equal(await cutoff.inputValue(), '2026-05-11');
});

test('a pre-fix citation with only an article ID recovers its day and page', async t => {
  const page = await replayPage(t);
  for (const id of ['140274049', await secondPageArticle(page)]) {
    await page.goto('https://replay.test/?view=replay#article-' + id);
    await page.locator('#article-' + id + ':focus').waitFor();
    const params = new URL(page.url()).searchParams;
    assert.equal(params.get('ticker'), 'AAPL');
    assert.equal(params.get('cutoff'), '2026-05-12');
    assert.equal(params.get('page'), id === '140274049' ? '1' : '2');
  }
});

async function secondPageArticle(page) {
  await page.locator('input[type=date]').fill('2026-05-12');
  await page.locator('article time[datetime^="2026-05-12"]').first().waitFor();
  await page.getByRole('button', { name: 'Next' }).click();
  return (await page.locator('article').first().getAttribute('id')).slice('article-'.length);
}
