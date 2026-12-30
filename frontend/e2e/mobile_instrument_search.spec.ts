import { expect, test, type Page } from '@playwright/test';

async function fixture(page: Page) {
  const seen = { searches: [] as URL[], bars: [] as URL[], news: [] as URL[] };
  let releaseSlow!: () => void;
  const slow = new Promise<void>(resolve => { releaseSlow = resolve; });
  await page.clock.setFixedTime(new Date('2026-12-30T05:00:00Z'));
  await page.addInitScript(() => sessionStorage.setItem('algo_trading_api_token', 'search-fixture'));
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    const market = url.searchParams.get('market') || 'IN';
    if (route.request().method() !== 'GET') return route.abort();
    if (url.pathname === '/api/search') {
      seen.searches.push(url);
      const q = url.searchParams.get('q');
      if (q === 'slow') await slow;
      if (q === 'error') return route.fulfill({ status: 503, json: { detail: 'Fixture offline' } });
      if (q === 'empty') return route.fulfill({ json: [] });
      return route.fulfill({ json: q === 'slow'
        ? [{ symbol: 'OLDTEST', name: 'Stale search fixture', market, sector: 'IT' }]
        : [{ symbol: 'ONLYCATALOG', name: 'Catalog-only company with very long name', market, sector: 'Technology' },
           { symbol: 'ANOTHER', name: 'Another company', market, sector: 'Finance', price: 98.5, freshness: 'FRESH' }] });
    }
    if (url.pathname.startsWith('/api/bars/')) {
      seen.bars.push(url);
      const symbol = decodeURIComponent(url.pathname.split('/').pop()!);
      return route.fulfill({ json: { symbol, market, provider: market === 'IN' ? 'upstox' : 'alpaca', feed_status: 'DELAYED',
        market_open: false, current_price: 102, bars: [
          { time: '2026-12-28', open: 100, high: 103, low: 98, close: 101, volume: 1000 },
          { time: '2026-12-29', open: 101, high: 103, low: 100, close: 102, volume: 1000 },
        ], history: { source: market === 'IN' ? 'upstox' : 'alpaca', price_basis: 'raw', status: 'READY', has_more: false } } });
    }
    if (url.pathname === '/api/news') { seen.news.push(url); return route.fulfill({ json: [] }); }
    if (url.pathname.endsWith('-stream') || url.pathname === '/api/stream')
      return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    if (url.pathname === '/api/quotes') return route.fulfill({ json: {} });
    if (url.pathname === '/api/regime') return route.fulfill({ json: { status: 'UNKNOWN', market } });
    if (url.pathname === '/api/plan') return route.fulfill({ json: {
      market, regime: { status: 'UNKNOWN' }, signals: [], shadow_signals: [], candidate_opportunities: [],
      pre_breakout_watchlist: [], data_warnings: [], universe_size: 0, passed_filters: 0
    } });
    if (url.pathname === '/api/value-radar') return route.fulfill({ json: { ideas: [], summary: {} } });
    return route.fulfill({ json: [] });
  });
  return { ...seen, releaseSlow };
}

async function openSearch(page: Page, touch = false) {
  const opener = page.locator('header').getByRole('button', { name: 'Search stocks', exact: true });
  if (touch) await opener.tap(); else await opener.click();
  const modal = page.getByRole('dialog', { name: 'Instrument search' });
  await expect(modal).toBeVisible();
  return { opener, modal, input: modal.getByRole('searchbox', { name: 'Search symbol or company name' }) };
}

for (const width of [320, 390]) {
  test.describe(`touch ${width}px`, () => {
    test.use({ viewport: { width, height: 844 }, hasTouch: true, isMobile: true });
    test('native result tap opens an actual catalog chart, not a watchlist route', async ({ page }) => {
      test.setTimeout(180000);
      const requests = await fixture(page);
      await page.goto('/');
      const { modal, input } = await openSearch(page, true);
      await input.fill('catalog');
      const result = modal.getByRole('button', { name: 'Open ONLYCATALOG chart' });
      await expect(result).toBeVisible();
      const box = (await result.boundingBox())!;
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 1);
      for (const control of [modal.getByRole('button', { name: 'Close search' }), modal.getByRole('button', { name: 'Add ONLYCATALOG to watchlist' }), modal.getByRole('button', { name: 'View ONLYCATALOG news' })]) {
        const b = (await control.boundingBox())!;
        expect(b.width).toBeGreaterThanOrEqual(44);
        expect(b.height).toBeGreaterThanOrEqual(44);
        expect(b.x + b.width).toBeLessThanOrEqual(width + 1);
      }
      await expect.poll(() => requests.searches.length).toBe(1);
      expect(requests.searches[0].searchParams.get('include_quotes')).toBe('false');
      if (width === 390) {
        // Model the short visible area while an on-screen keyboard is raised.
        await page.setViewportSize({ width, height: 420 });
        await expect.poll(async () => {
          const bounds = await modal.boundingBox();
          return !!bounds && bounds.y + bounds.height <= 421;
        }).toBeTruthy();
        await expect(result).toBeVisible();
      }
      // Tap the name, not merely the separate icon or a synthetic click.
      await result.getByText('Catalog-only company with very long name', { exact: false }).tap();
      await expect(modal).toHaveCount(0);
      if (width === 390) await page.setViewportSize({ width, height: 844 });
      const chart = page.getByRole('dialog', { name: /ONLYCATALOG/ });
      await expect(chart.getByTestId('chart-ready')).toBeVisible({ timeout: 20000 });
      expect(requests.bars.some(url => url.pathname.endsWith('/ONLYCATALOG') && url.searchParams.get('market') === 'IN')).toBeTruthy();
      await expect(page).toHaveURL(/\/$/);
      await chart.getByRole('button', { name: 'Close (Esc)' }).tap();
      await expect(chart).toHaveCount(0);
      await expect(page.locator('[aria-label="Open workspaces"]').getByRole('button', { name: 'ONLYCATALOG', exact: true })).toHaveCount(1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
    });
  });
}

test('desktop arrows and Enter open the selected chart, Escape dismisses and restores header focus', async ({ page }) => {
  test.setTimeout(120000);
  const requests = await fixture(page);
  await page.goto('/');
  let { modal, input, opener } = await openSearch(page);
  await expect(input).toBeFocused();
  await input.fill('catalog');
  await expect(modal.getByRole('button', { name: 'Open ANOTHER chart' })).toBeVisible();
  await input.press('ArrowDown');
  await input.press('Enter');
  const chart = page.getByRole('dialog', { name: /ANOTHER/ });
  await expect(chart.getByTestId('chart-ready')).toBeVisible({ timeout: 20000 });
  await expect(page).toHaveURL(/\/$/);
  expect(requests.bars.some(url => url.pathname.endsWith('/ANOTHER'))).toBeTruthy();
  await chart.getByRole('button', { name: 'Close (Esc)' }).click();
  await page.locator('header').getByRole('button', { name: 'United States', exact: true }).click();
  const beforeReopen = requests.bars.length;
  await page.locator('[aria-label="Open workspaces"]').getByRole('button', { name: 'ANOTHER', exact: true }).click();
  await expect(chart.getByTestId('chart-ready')).toBeVisible({ timeout: 20000 });
  await expect.poll(() => requests.bars.slice(beforeReopen).some(url => url.pathname.endsWith('/ANOTHER') && url.searchParams.get('market') === 'IN')).toBe(true);
  await chart.getByRole('button', { name: 'Close (Esc)' }).click();
  ({ modal, input, opener } = await openSearch(page));
  await input.press('Escape');
  await expect(modal).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test('search ignores a late previous result and distinguishes errors from zero results', async ({ page }) => {
  test.setTimeout(120000);
  const requests = await fixture(page);
  await page.goto('/');
  const { modal, input } = await openSearch(page);
  await input.fill('slow');
  await expect.poll(() => requests.searches.some(url => url.searchParams.get('q') === 'slow')).toBe(true);
  await input.fill('catalog');
  await expect(modal.getByRole('button', { name: 'Open ONLYCATALOG chart' })).toBeVisible();
  requests.releaseSlow();
  await expect(modal.getByText('Stale search fixture')).toHaveCount(0);
  await input.fill('catalog ');
  await expect(modal.getByRole('button', { name: 'Open ONLYCATALOG chart' })).toBeVisible();
  await input.fill('error');
  await expect(modal.getByText('Unable to search right now. Please retry.')).toBeVisible();
  await expect(modal.getByRole('button', { name: 'Retry search' })).toBeVisible();
  await input.fill('empty');
  await expect(modal.getByText('No matching instruments', { exact: false })).toBeVisible();
  await expect(modal.getByText('Unable to search right now.', { exact: false })).toHaveCount(0);
});

test('secondary news action filters the actual symbol and does not open a chart', async ({ page }) => {
  test.setTimeout(120000);
  const requests = await fixture(page);
  await page.goto('/');
  const { modal, input } = await openSearch(page);
  await input.fill('catalog');
  await modal.getByRole('button', { name: 'View ONLYCATALOG news' }).click();
  await expect(page).toHaveURL(/\/news\?symbol=ONLYCATALOG/);
  await expect(page.getByPlaceholder('Search symbol (e.g. RELIANCE)...')).toHaveValue('ONLYCATALOG');
  await expect.poll(() => requests.news.some(url => url.searchParams.get('symbol') === 'ONLYCATALOG')).toBe(true);
  expect(requests.bars).toHaveLength(0);
});
